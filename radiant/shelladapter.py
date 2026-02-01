# Radiant - Shell Adapter for Radiant

import argparse
import configparser
import subprocess
import shlex
import os

from retry.api import retry_call

from .lib import util
from .lib.timer import Timer
from .lib import amqp
from .lib.simpleparser import SimpleXmlParser

DEFAULT_SLEEPDELTA = 30
DEFAULT_SLEEPMAX = 600

DEFAULT_ROLE_GENERIC="friend"
DEFAULT_ROLE_FACSTAFF="googlefacstaff"
DEFAULT_ROLE_STUDENT="googlestudent"

class ShellAdapterApp:

    def __init__(self):
        """
        Initialize the Shell Adapter Application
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
                'ShellAdapter-{}'.format(self.cfg['recipient']['name']), **self.cfg['log'])
        util.debug_startup(self.logger, self.args, self.cfg)

        # Apply Configuration
        self.name = self.cfg['recipient']['name']
        self.cmd = self.cfg['recipient']['cmd']
        self.sleepdelta = self.cfg.get('recipient', 'sleepdelta', fallback=DEFAULT_SLEEPDELTA)
        self.sleepmax = self.cfg.get('recipient', 'sleepmax', fallback=DEFAULT_SLEEPMAX)
        self.ldi_stdin = self.cfg.getboolean('recipient', 'ldi_stdin', fallback=False)
        self.timeout = self.cfg.get('recipient', 'timeout', fallback=None)
        self.events = util.lowerSplitOrNone(self.cfg.get('recipient', 'events', fallback=None))
        self.role_generic = self.cfg.get('recipient', 'role_generic', fallback=DEFAULT_ROLE_GENERIC)
        self.role_facstaff = self.cfg.get('recipient', 'role_facstaff', fallback=DEFAULT_ROLE_FACSTAFF)
        self.role_student = self.cfg.get('recipient', 'role_student', fallback=DEFAULT_ROLE_STUDENT)

        self.logger.info('events filter is {}'.format(str(self.events)))
        if 'ldiperson' in self.events:
            self.roles = util.lowerSplitOrNone(self.cfg.get('recipient', 'roles', fallback=None))
            self.logger.info('roles filter is {}'.format(str(self.roles)))
        else:
            self.logger.info('no roles filter because self.events does not contain ldiperson')

        log_base = self.cfg.get('shelladapter', 'shell_call_log_base', fallback=None)
        logfile = self.cfg['recipient']['logfile']
        self.call_log = os.path.join(log_base, logfile) if log_base else logfile

        # Setup AMQP Consumer
        self.amqp = amqp.Amqp(self.logger, **self.cfg['amqp'])
        self.amqp.add_consumer('ldi', self.cfg['shelladapter']['exchange_ldi'],
                self.cfg['recipient']['queue'], self.receive)

    def _configargs(self):
        """
        Set up command line argument parsing, return args namespace
        """
        parser = argparse.ArgumentParser(
                description='Radiant Shell Adapter - push LDI events to Shell Scripts')
        parser.add_argument('-c', '--configfile', required=True,
                help='Specify path to configuration file')
        parser.add_argument('--test', default=False, action='store_true',
                help='Test Mode - acknowledge messages but do not call shell')
        return parser.parse_args()

    def parse_message(self, message):

        # TODO: fill this in with additional values from possible LDI messages as needed

        parser = SimpleXmlParser(self.logger, message['ldi'])

        if message['eqnm'].upper() == 'LDIPERSON':
            return parser.parseLdiPerson()
        else:
            raise ValueError('ShellAdapter has not implemented {}'.format(message['eqnm'].upper()))

    def prepare_call(self, data):
        """
        Build exact shell command line from configuration.
        Configured string is formatted with keys and values in data.

        :param data: dict of keys and values to replace in cmd string
        :return: string, the formatted shell command
        """

        return self.cmd.format(**data)

    def call_shell(self, prepared, message):
        """
        Given a shell command and a message object, time and log the call of the shell command
        :param prepared: string of fully prepared shell command (don't forget quoting)
        :param message: the message object we are currently processing
        """

        timer = Timer()

        sp = subprocess.run(shlex.split(prepared),
                input = message if self.ldi_stdin else None,
                encoding ='utf-8',
                timeout = self.timeout,
                capture_output = True)

        time = str(timer.done())
        util.simple_log(self.call_log, 'SHELL,{}'.format(self.name), message, prepared, str(sp.returncode), time, repr(sp.stdout), repr(sp.stderr))

        sp.check_returncode()

    def determine_type(self, roles):
        """
        Determine the user's type based on ROLEs.
        facstaff > student > generic > unknown
        :param roles: array of string roles that can include REDACTED
        All roles will be convered to lowercase before comparison.
        """

        lroles = list(map(lambda x: x.lower(), roles))

        usertype='unknown'
        if self.role_generic in lroles:
            usertype='generic'
        if self.role_facstaff in lroles:
            usertype='facstaff'
        if self.role_student in lroles:
            usertype='student'

        return usertype

    def receive(self, message):

        mid = "{}:{}".format(message['eqnm'], message['seqno'])

        if self.events and message['eqnm'].lower() not in self.events:
            self.logger.info('Received message {}, event filter miss, discarding'.format(mid))
            return True

        parsed = self.parse_message(message)
        self.logger.debug('Available Replacements: {}'.format(str(parsed['data'])))
        self.logger.debug('{} is LDIPERSON with roles {}'.format(mid, str(parsed['roles'])))

        if self.roles and message['eqnm'].lower() == 'ldiperson' and not self.roles.intersection(parsed['roles']):
            self.logger.info('Received message {}, role filter miss, discarding'.format(mid))
            return True

        # Determine usertype and add to data
        parsed['data']['USERTYPE'] = self.determine_type(parsed['roles'])
        self.logger.debug('Determined usertype for {} is {}'.format(mid, parsed['data']['USERTYPE']))

        # Possible that config contains a key that we don't.  Mark this in the log and then die.
        try:
            if self.args.test:
                self.logger.info('Received message {} in TEST MODE'.format(mid))
                self.logger.info('Would have called: ' + self.prepare_call(parsed['data']))
                return True

            prepared = self.prepare_call(parsed['data'])
        except KeyError as e:
            self.logger.warn('Could not call self.cmd: {} not in available data {}, DISCARDING'.format(e, parsed['data']))
            return True

        self.logger.info('Received message {}, calling {}'.format(mid, prepared))

        self.call_shell(prepared, message)
        #retry_call(self.call_shell, fargs=[prepared, message],
        #        jitter=self.sleepdelta, max_delay=self.sleepmax, logger=self.logger)

    def main(self):

        self.amqp.connect()
        self.amqp.consume_loop()

        self.logger.info('Shutting Down')

def main():
    app = ShellAdapterApp()
    app.main()

if __name__ == '__main__':
    main()
