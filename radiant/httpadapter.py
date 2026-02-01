# Radiant - HTTP Adapter for Radiant

import json
import time
import datetime
import os
import random
import argparse
import configparser

import requests
from lxml import etree
from retry.api import retry_call

from .lib import util
from .lib.timer import Timer
from .lib import amqp

DEFAULT_SLEEPDELTA = 30
DEFAULT_SLEEPMAX = 600

def genTimestamp():
    """
    Generates a Java-compatible timestamp (unix timestamp + miliseconds (ms since jan 1 1970))
    Is very very fast so can be called from sync or async.
    """
    return round(time.time() * 1000)

def genMessageId(timestamp, seqno, ip):

    mac = ':'.join('{:02X}'.format(round(random.random() * 255)) for _ in range(6))
    pid = os.getpid()

    return 'ID:{}-{}({})-{}-{}'.format(seqno, ip, mac, pid, timestamp)

def genHeaders(message, ip):

    timestamp = str(genTimestamp())
    messageId = genMessageId(timestamp, message['seqno'], ip)

    return {
        # These headers are RFC-supported and have some namespacing
        'RDI-Timestamp': timestamp,
        'RDI-Message-Id': messageId,
        'RDI-Message-Seqno': str(message['seqno']),
        'RDI-Version': '3.0',

        # These headers are standard HTTP
        'Content-Type': 'text/xml; charset=UTF-8',
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache'
    }

class HTTPAdapterApp:

    def __init__(self):
        """
        Initiailize the HTTP Adapter Application
        """
        # Parse Arguments
        self.args = self._configargs()

        # Load Configuration
        self.cfg = configparser.ConfigParser()
        self.cfg.read(self.args.configfile)
        include = self.cfg.get('recipient', 'include', fallback=None)
        if include:
            self.cfg.read(util.reltofile(self.args.configfile, include))

        # Setup Logger
        self.logger = util.setup_logger(
                'HTTPAdapter-{}'.format(self.cfg['recipient']['name']), **self.cfg['log'])
        util.debug_startup(self.logger, self.args, self.cfg)

        # Apply Configuration
        self.name = self.cfg['recipient']['name']
        self.url = self.cfg['recipient']['url']
        self.sleepdelta = self.cfg.get('recipient', 'sleepdelta', fallback=DEFAULT_SLEEPDELTA)
        self.sleepmax = self.cfg.get('recipient', 'sleepmax', fallback=DEFAULT_SLEEPMAX)

        request_base = self.cfg.get('httpadapter', 'http_request_log_base', fallback=None)
        logfile = self.cfg['recipient']['logfile']
        self.request_log = os.path.join(request_base, logfile) if request_base else logfile

        events = util.lowerSplitOrNone(self.cfg.get('recipient', 'events', fallback=None))

        self.auth = None
        user = self.cfg.get('recipient', 'user', fallback=None)
        if user:
            self.auth = (user, self.cfg['recipient']['password'])

        # Setup AMQP Consumer
        self.amqp = amqp.Amqp(self.logger, **self.cfg['amqp'])
        self.amqp.add_consumer('ldi', self.cfg['httpadapter']['exchange_ldi'],
                self.cfg['recipient']['queue'], self.receive)

        # Configure IP Address
        self.ip_service = self.cfg['httpadapter']['ip_service']
        self.ip_requery = datetime.timedelta(seconds=int(self.cfg['httpadapter']['ip_requery']))
        self.ip_lastrequery = datetime.datetime.min
        self.requery_ip()

    def _configargs(self):
        """
        Set up command line argument parsing, return args namespace
        """
        parser = argparse.ArgumentParser(
                description='Radiant HTTP Adapter - push LDI events to HTTP listeners')
        parser.add_argument('-c', '--configfile', required=True,
                help='Specify path to configuration file')
        parser.add_argument('--test', default=False, action='store_true',
                help='Test Mode - acknowledge messages but do not HTTP Push')
        return parser.parse_args()

    def requery_ip(self):
        dtmin = self.ip_lastrequery == datetime.datetime.min
        now = datetime.datetime.now()
        if now - self.ip_lastrequery > self.ip_requery:
            self.ip_lastrequery = now
            try:
                self.ip = requests.get(self.ip_service).text.strip()
                self.logger.info('IP query from {} returned {}'.format(self.ip_service, self.ip))
            except Exception as e:
                if dtmin:
                    self.logger.error('Could not initialize IP address from {}: {}'.format(self.ip_service, e))
                    raise e
                else:
                    self.logger.warn('IP query from {} raised {}'.format(self.ip_service, e))

    def http_push(self, message):

        timer = Timer()

        timestamp = genTimestamp()
        messageId = genMessageId(timestamp, message['seqno'], self.ip)

        headers = genHeaders(message, self.ip)

        res = requests.post(self.url, auth=self.auth, headers=headers, data=message['ldi'])
        req = res.request

        time = timer.done()
        writefail = None
        try:
            util.simple_log(self.request_log, 'HTTP,{}'.format(self.name), message, str(res.status_code), str(time))
        except Exception as e:
            writefail = e

        res.raise_for_status()

        self.logger.info('Message {} delivered to {} in {}s'.format(message['seqno'], self.name, time))

        if writefail:
            self.logger.error('Exception raised writing to {} but message was already delivered in {}s: {}'.format(
                self.request_log, time, writefail))

    def receive(self, message):

        if self.args.test:
            self.logger.info('Received message {}, writing to stdout')
            util.pretty_print_xml(message['ldi'])

        else:

            try:
                if message['eqnm'].lower() not in self.events:
                    self.logger.info('Received message {}, event filter miss, discarding'.format(mid))
                    return True
            except AttributeError:
                pass
    
            self.requery_ip()
    
            mid = "{}:{}".format(message['eqnm'], message['seqno'])

            self.logger.info('Recived message {}, sending to client {}'.format(mid, self.url))
    
            retry_call(self.http_push, fargs=[message],
                    jitter=self.sleepdelta, max_delay=self.sleepmax, logger=self.logger,
                    exceptions=requests.exceptions.RequestException)

    def main(self):

        self.amqp.connect()
        self.amqp.consume_loop()

        self.logger.info('Shutting Down')

def main():
    app = HTTPAdapterApp()
    app.main()

if __name__ == '__main__':
    main()
