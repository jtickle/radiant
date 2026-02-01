# Radiant - Message Gateway

import time
import datetime
import argparse
import configparser

from .lib import util
from .lib.timer import Timer
from .lib import amqp
from .lib import oraclegateway
from .lib.messagebuilder import MessageBuilder
from .lib.ldievent import LDIEvent

DEFAULT_BATCH=50
DEFAULT_WAIT=5

def _add_offset_limit_args(parser):
    parser.add_argument('--offset', type=int, default=0,
            help='Skip this many results when fetching')
    parser.add_argument('--limit', type=int, default=2147483647,
            help='Only fetch this many results')

def _add_batch_wait_args(parser):
    parser.add_argument('--batch', type=int, default=-1,
            help='Fetch messages in this batch size')
    parser.add_argument('--wait', type=int, default=-1,
            help='Wait time in seconds between batches')

def _dict_to_logstr(m):
    ret = ""
    first = True
    for k in sorted(m.keys()):
        ret += "{}{}:{}".format("" if first else ",", k, m[k])
        first = False
    return ret

def _tuple_list_to_logstr(m):
    ret = ""
    first = True
    for t in m:
        ret += "{}{}".format("" if first else ",", ':'.join(t))
        first = False
    return ret

class GatewayApp:

    def __init__(self):
        """
        Initialize the Gateway Application
        """
        # Parse Arguments
        self.args = self._configargs()

        # Load Configuration
        self.cfg = configparser.ConfigParser()
        self.cfg.read(self.args.configfile) 

        # Fix Batch Wait
        try:
            self.batch = self.args.batch
            if self.batch < 1:
                if 'batch' in self.cfg['gateway']:
                    self.batch = self.cfg['gateway']['batch']
                else:
                    self.batch = DEFAULT_BATCH
        except:
            pass
        try:
            self.wait = self.args.wait
            if self.wait < 0:
                if 'wait' in self.cfg['gateway']:
                    self.wait = self.cfg['gateway']['wait']
                else:
                    self.wait = DEFAULT_WAIT
        except:
            pass

        # Setup Logger
        self.logger = util.setup_logger('Gateway', **self.cfg['log'])
        util.debug_startup(self.logger, self.args, self.cfg)

        # Setup AMQP Producer
        self.amqp = amqp.Amqp(self.logger, **self.cfg['amqp'])
        self.amqp.add_producer('ldi', self.cfg['gateway']['exchange_ldi'])

        # Configure LDI Message Builder
        ldicfg = configparser.ConfigParser()
        ldicfg.optionxform=str
        ldicfg.read(util.reltofile(self.args.configfile, self.cfg['gateway']['ldi_config_file']))
        self.xml = MessageBuilder(self.logger)
        for eqnm in [k for k,v in dict(ldicfg['events']).items() if v == 'enabled']:
            self.xml.register_module(LDIEvent(self.logger, eqnm, ldicfg[eqnm]))

        # Configure LDI Logs
        self.params_log = self.cfg['gateway']['params_log']
        self.raw_log = self.cfg['gateway']['raw_log']
        self.ldi_log = self.cfg['gateway']['ldi_log']
        self.logger.info('Params will log to {}'.format(self.params_log))
        self.logger.info('Raw K=V will log to {}'.format(self.raw_log))
        self.logger.info('LDI XML will log to {}'.format(self.ldi_log))

        # Connect to Oracle
        self.db = oraclegateway.OracleGateway(self.logger, **self.cfg['oracle'])
        for eqnm in self.cfg['eqnms']:
            if self.cfg['eqnms'][eqnm] != 'enabled':
                continue
            self.db.register_eqnm(eqnm,
                    self.cfg[eqnm]['query'],
                    self.cfg[eqnm]['params'].split(','))

    def _configargs(self):
        """
        Set up command line argument parsing, return args namespace
        """
        parser = argparse.ArgumentParser(
                description='Radiant Gateway - read LDI events from Banner Oracle Database')
        parser.add_argument('-c', '--configfile', required=True,
                help='Specify path to configuration file')

        sp = parser.add_subparsers(dest='command')
        sp.required = True

        monitor = sp.add_parser('monitor',
                help='Process Unhandled Messages Continuously')
        monitor.set_defaults(get_messages=self.monitor)
        _add_batch_wait_args(monitor)

        once = sp.add_parser('once',
                help='Process Unhandled Messages Once')
        once.set_defaults(get_messages=self.once)
        _add_offset_limit_args(once)

        rang = sp.add_parser('range',
                help='Process all message IDs in a range')
        rang.set_defaults(get_messages=self.idrange)
        rang.add_argument('first', type=int,
                help='First message ID in range, inclusive')
        rang.add_argument('last', type=int,
                help='Last message ID in range, exclusive')
        _add_batch_wait_args(rang)

        query = sp.add_parser('query',
                help='Query the Messages Table by EQNM')
        query.set_defaults(get_messages=self.eqnmquery)
        query.add_argument('eqnm',
                help='Specify the EQNM code to query')
        _add_offset_limit_args(query)

        return parser.parse_args()

    def process_batch(self, fn):
        """
        Process a batch of results from the database
        Convert DB data to a consistent message format
        Time the process for reporting
        """

        timer = Timer()
        c = 0

        log_params = lambda valid, event: util.simple_log(self.params_log, 'PARAMS', event, valid, _dict_to_logstr(event['params']))

        event_gen = fn()
        for event in event_gen:

            self.logger.info('Getting event for seqno {}'.format(event['seqno']))

            message = self.db.get_message(event)
            if message is None or len(message) == 0:
                if message is None:
                    self.logger.debug('Message {} was invalid, possibly because relevant EQNM was disabled, marking WONTPROCESS'.format(event))
                elif len(message) == 0:
                    self.logger.warn('Message {} is length 0, marking WONTPROCESS'.format(event))
                log_params('INVALID', event)
                self.db.mark_wontprocess(event)
                continue

            log_params('VALID', event)

            del event['params']
            event['raw'] = message
            util.simple_log(self.raw_log, 'RAW', event, _tuple_list_to_logstr(event['raw']))
            yield event
            c += 1

        self.logger.info('{} events processed in {}s'.format(c, timer.done()))

    def monitor(self, batch=None, wait=None):
        """
        Repeatedly query the database for more unhandled messages
        until the program is shut down, in batches of size batch and
        waiting wait seconds between batches
        """
        
        batch = int(self.batch if batch is None else batch)
        wait = int(self.wait if wait is None else wait)

        self.logger.info('Monitoring for new unhandled messages')
        while True:
            yield from self.once(offset=0, limit=batch)
            self.logger.debug('Sleeping {}'.format(wait))
            time.sleep(wait)
        self.logger.info('Stopping monitoring for new unhandled messages')

    def once(self, offset=None, limit=None):
        """
        Query the database one time for unhandled messages offset from the
        beginning of results, limited to limit results
        """

        offset = int(self.args.offset if offset is None else offset)
        limit = int(self.args.limit if limit is None else limit)

        self.logger.info('Getting unhandled messages offset {} limit {}'.format(offset, limit))
        yield from self.process_batch(lambda: self.db.get_unhandled_events(offset, limit))
            
    def eqnmquery(self, eqnm=None, offset=None, limit=None):
        """
        Query the database for all messages matching a given EQNM code
        offset from the beginning of results, limited to limit results
        """

        eqnm = int(self.args.eqnm if eqnm is None else eqnm)
        offset = int(self.args.offset if offset is None else offset)
        limit = int(self.args.limit if limit is None else limit)

        self.logger.info('Querying messages with EQNM {} offset {} limit {}'.format(eqnm, offset, limit))
        yield from self.process_batch(lambda: self.db.get_events_sample_by_eqnm(eqnm, offset, limit))

    def idrange(self, first=None, last=None, batch=None, wait=None):
        """
        Query the database for all messages with first <= msgid < lasst
        in groups of batch, waiting wait seconds between batches
        """
        
        first = int(self.args.first if first is None else first)
        last = int(self.args.last if last is None else last)
        batch = int(self.batch if batch is None else batch)
        wait = int(self.wait if wait is None else wait)

        self.logger.info(('Querying ALL messages with {} <= msgid < {} and ' +
                'sleeping {}s between batches of {}').format(first, last, batch, wait))

        while first < last:
            nxt = first + batch
            if nxt > last:
                nxt = last

            self.logger.info('Querying all messages with {} <= msgid < {}'.format(first, nxt))
            yield from self.process_batch(lambda: self.db.get_events_by_range(first, nxt))
            first += batch

            if first < last:
                self.logger.info('Sleeping {}'.format(wait))
                time.sleep(wait)

    def main(self):
        """
        Main program loop
        """

        # Test if AMQP can be connected first.  AMQP will regularly have to be reconnected
        # due to the blocking of cx_Oracle
        self.amqp.connect()
        if not self.amqp.connected():
            self.logger.error('Tested the AMQP waters and drew back a nub.  Shutting down.')
            return

        # Loop over messages returned by whatever mechanism the user chose
        for message in self.args.get_messages():

            # Log receipt of message in system log and in raw message log
            self.logger.info('Oracle Produced Message {}'.format(message['seqno']))

            # Mark the message as processing in the source DB
            self.db.mark_processing(message)

            # Generate the LDI message
            xml = self.xml.build_xml(message['eqnm'], message['raw'])
            del message['raw']
            message['ldi'] = xml
            util.simple_log(self.ldi_log, 'LDI', message, message['ldi'].replace('\n','\\n'))

            try:
                # Publish the message to AMQP and mark processed in the DB
                result = self.amqp.publish('ldi', message)
                if result:
                    self.db.mark_processed(message)
                else:
                    self.db.mark_unprocessed(message)
                    raise RuntimeError('Could not publish message {}'.format(message['seqno']))
            except:
                # If there's a problem, mark the message unprocessed in the DB
                self.db.mark_unprocessed(message)
                raise

        self.logger.info('Shutting Down')

def main():
    app = GatewayApp()
    app.main()

if __name__ == '__main__':
    main()
