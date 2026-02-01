# Radiant - Utilities

import os
import signal
import logging
import logging.handlers
import datetime

from lxml import etree

def nowstr():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S,%f')

def reltofile(base, target):
    """
    Find the absolute path of 'target' relative to 'base'
    """
    if isinstance(base, list):
        base = base[0]
    baseabs = os.path.abspath(base)
    basepath = os.path.dirname(baseabs)
    return os.path.join(basepath, target)

def simple_log(logfile, logtype, message, *args):
    """
    Open for appending, write, and close a simple log file
    """
    with open(logfile, 'a') as f:
        towrite = [nowstr(), logtype, message['eqnm'], str(message['seqno'])]
        towrite.extend(args)
        f.write(",".join(towrite)+"\n")

DEFAULT_LOG_FORMAT = '{asctime} {process} {levelname} {name}:{filename}:{lineno} {message}'
DEFAULT_LOG_STYLE = '{'

def setup_logger(name, stdout=True, path=None, level=logging.INFO, fmt=DEFAULT_LOG_FORMAT, style=DEFAULT_LOG_STYLE, handlers=[]):
    """
    Configure a logger, setup formatter.  Can do stdout AND file.
    """

    logger = logging.getLogger(name)

    # Extend handlers with default stdout and file
    if stdout:
        handlers.append(logging.StreamHandler())
    if path:
        handlers.append(logging.handlers.WatchedFileHandler(path))

    # Configure formatting
    formatter = logging.Formatter(fmt, style=style)
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    # Set Log Level
    logger.setLevel(level)

    return logger

def debug_startup(logger, in_args, in_cfg):

    args = vars(in_args)
    cfg = {}
    for section, data in in_cfg.items():
        for k, v in data.items():
            cfg[section+':'+k] = v

    keylen = 0
    for k in args:
        if len(k) > keylen:
            keylen = len(k)
    for k in cfg:
        if len(k) > keylen:
            keylen = len(k)

    debugtpl = "{:4} {:>"+str(keylen)+"}:{}"
    for k,v in args.items():
        logger.info(debugtpl.format('args', k, v))
    for k,v in cfg.items():
        # If 'pass' is in key, redact the value
        try:
            k.index('pass')
            v = 'POTENTIAL PASSWORD REDACTED'
        except ValueError:
            pass
        logger.info(debugtpl.format('cfg', k, v))

def pretty_print_xml(decoded):
    root = etree.XML(decoded.encode('utf-8'))
    print(etree.tostring(root, pretty_print=True).decode('utf-8'))

def lowerSplitOrNone(x):
    if x:
        return set(x.lower().split(','))
    return x
