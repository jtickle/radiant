# Radiant - Assertion Library

def unexpected(key, val):

    raise AssertionError('assertion failed for {}: unexpected key with value {}'.format(key, val))

def equals(key, val, expected):

    if val != expected:
        raise AssertionError('assertion failed for {}: {} == {}'.format(key, val, expected))

def inlist(key, val, possible):
    
    if val not in possible:
        raise AssertionError('assertion failed for {}: {} in [{}]'.format(key, val, ", ".join(possible)))

def integer(key, val):

    try:
        int(val)
    except ValueError:
        raise AssertionError('assertion failed for {}: {} is integer'.format(key, val))

def numeric(key, val):

    if not val.isdigit():
        raise AssertionError('assertion failed for {}: {} is numeric'.format(key, val))

def bycfg(cfg, key, val):

    if cfg == 'integer':
        integer(key, val)
    elif cfg == 'numeric':
        numeric(key, val)
