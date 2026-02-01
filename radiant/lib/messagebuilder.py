# Radiant - LDI Message Builder - Message Builder

import datetime

from lxml import etree
from collections import OrderedDict

def recurse_ldi(el_parent, ldi):

    for node in ldi:

        el = etree.SubElement(el_parent, node.tag, node.attrs)

        if hasattr(node, 'text'):
            el.text = node.text

        recurse_ldi(el, node.children)

def build_header(el_parent):

    el_properties = etree.SubElement(el_parent, 'properties')

    el_datasource = etree.SubElement(el_properties, 'datasource')
    el_datasource.text = 'Example ERP System'

    el_datetime = etree.SubElement(el_properties, 'datetime')
    now = datetime.datetime.now()
    now = now.replace(microsecond=0)
    el_datetime.text = now.isoformat()

    return el_properties

def build_message(ldi):
    ret = '<?xml version="1.0" encoding="UTF-8"?>' + "\n" + \
          '<!DOCTYPE enterprise SYSTEM "ldisp-2.0.dtd">'

    el_top = etree.Element('enterprise')

    build_header(el_top)

    recurse_ldi(el_top, [ldi])

    return ret + etree.tostring(el_top).decode()

class MessageBuilder:

    def __init__(self, logger):
    
        self.logger = logger
        self.modules = {}

    def register_module(self, module):
    
        self.modules[module.eqnm] = module.convert

        self.logger.info('Module {} registered'.format(module.eqnm))

    def build_xml(self, eqnm, message):

        data = self.modules[eqnm](message)

        try:
            return build_message(data)
        except:
            self.logger.error('Message EQNM is {}'.format(eqnm))
            for i in data.walk():
                self.logger.error(i)
            raise

