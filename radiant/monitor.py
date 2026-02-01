# Radiant - Monitoring Tools

import argparse
import configparser
import logging

import nagiosplugin
import cx_Oracle

logger = logging.getLogger('nagiosplugin')

def parse_arguments():
    parser = argparse.ArgumentParser(description='Monitoring Tools for Radiant')
    parser.add_argument('-c', '--config', metavar='configfile', nargs=1, default='radiantmonitor.conf', help='Specify location of configuration file')
    parser.add_argument('-W', '--warning', metavar='RANGE', default='', help='return warning if queue is outside RANGE')
    parser.add_argument('-C', '--critical', metavar='RANGE', default='', help='return critical if queue is outside RANGE')
    parser.add_argument('-v', '--verbose', action='count', default=0)
    parser.add_argument('-t', '--timeout', metavar='SECONDS', default=60)
    parser.add_argument('monitor', nargs="*", help='Monitor to run (connections and monitors defined in config)')
    return parser.parse_args()

def parse_config(configfile):
    config = configparser.ConfigParser()
    config.read(configfile)

    connections = {}
    monitors = {}

    for section in config.sections():
        category, name = section.split(' ')
        if category == 'connection':
            connections[name] = dict(config[section])
        elif category == 'monitor':
            monitors[name] = dict(config[section])
        else:
            raise ValueError("Config section should only be [connection NAME] or [monitor NAME], found [{}]".format(section))

    return connections, monitors

def connect(cfg):
    conn = cx_Oracle.connect(cfg['user'], cfg['pass'], cfg['dsn'])
    if 'timeout' in cfg:
        conn.callTimeout = int(cfg['timeout'])
    return conn

def is_connected(cfg):

    if 'dbconn' not in cfg:
        return False

    # To see if Oracle is open, we have to perform a quick operation and check for error
    try:
        cfg['dbconn'].external_name
    except cx_Oracle.DatabaseError:
        return False
    return True

def connect_if_necessary(cfg):
    if not is_connected(cfg):
        cfg['dbconn'] = connect(cfg)

def get_status(con, mon):
    cursor = con['dbconn'].cursor()
    cursor.execute(mon['query'])
    return cursor.fetchone()[0]

def get_monitor_and_connection(name, monitors, connections):

    monitor = monitors[name]
    connection_name = monitor['connection']

    if connection_name not in connections:
        raise ValueError("Requested connection {} not found in configuration".format(connection_name))

    connection = connections[connection_name]

    return monitor, connection

def monitor(monitors, connections):

    for monitor_name in monitors:

        monitor, connection = get_monitor_and_connection(monitor_name, monitors, connections)
        connect_if_necessary(connection)
        yield monitor_name, get_status(connection, monitor)

class RadiantQueues(nagiosplugin.Resource):

    def __init__(self, connections, monitors):
        self.connections = connections
        self.monitors = monitors

    def probe(self):

        for name, value in monitor(self.monitors, self.connections):
            yield nagiosplugin.Metric(name, value)

class MonitorApp():

    @nagiosplugin.guarded
    def main(self):

        args = parse_arguments()

        connections, monitors = parse_config(args.config)

        # If specific monitor(s) are specified, only look at them.
        # Otherwise, look at all defined monitors.
        # Useful for testing.  For production monitoring, Nagios/NRPE
        # should be configured with one monitor per "service".
        if len(args.monitor) > 0:
            to_monitor = {}
            for monitor_name in args.monitor:
                if monitor_name not in monitors:
                    raise ValueError("Requested monitor {} not found in configuration".format(monitor_name))
                to_monitor[monitor_name] = monitors[monitor_name]

            monitors = to_monitor

        def mon_to_fmt(name):
            return "{{value}} messages in queue {qname}".format(qname = name)

        contexts = [nagiosplugin.ScalarContext(name, args.warning, args.critical, fmt_metric=mon_to_fmt(name))
                for name in monitors]

        check = nagiosplugin.Check(
                RadiantQueues(connections, monitors),
                *contexts)

        check.main(args.verbose, args.timeout)

def main():
    app = MonitorApp()
    app.main()

if __name__ == '__main__':
    main()
