# Radiant - Simple XML Parser for Radiant

from lxml import etree

class SimpleXmlParser:

    def __init__(self, logger, xmldata):

        self.logger = logger
        self.xml = etree.XML(xmldata.encode('utf-8'))

    def getByDict(self, d):

        part = {}
        for k, v in d.items():
            part[k] = self.xml.xpath(v)

        return part

    def takeone(self, part, pkey, ret, rkey, required=False, fallback=''):
        if not isinstance(pkey, list):
            pkey=[pkey]
        success = False
        try:
            for k in pkey:
                if len(part[k]) > 0 and part[k][0].text is not None:
                    ret[rkey] = part[k][0].text
                    success = True
                    del part[k]
                    break
                del part[k]
        except Exception:
            self.logger.warn('WARNING: exception caught while preocessing event', exc_info=True)
        if not success:
            if required:
                self.logger.warn('WARNING: no {} in LDI event'.format(' or '.join(pkey)))
            ret[rkey] = fallback

    def parseLdiPerson(self):
        part = self.getByDict({
            'userids': '/enterprise/person/userid',
            'nickname': '/enterprise/person/name/nickname',
            'surname': '/enterprise/person/name/n/family',
            'givenname': '/enterprise/person/name/n/given',
            'prefix': '/enterprise/person/name/n/prefix',
            'suffix': '/enterprise/person/name/n/suffix',
            'partnames': '/enterprise/person/name/n/partname',
            'email': '/enterprise/person/email',
            'iroles': '/enterprise/person/institutionrole',
            'roles': '/enterprise/person/extension/luminisperson/customrole'})

        ret = {}

        for i, v in enumerate(part['userids']):
            mod = ''.join(filter(str.isalnum, v.attrib['useridtype'].upper()))
            ret['USERID_' + mod] = v.text.lower()
        del part['userids']

        roles = set()
        for i, v in enumerate(part['iroles']):
            roles.add(v.attrib['institutionroletype'].lower())
        del part['iroles']
        for i, v in enumerate(part['roles']):
            roles.add(v.text.lower())
        del part['roles']
    
        self.takeone(part, ['nickname', 'givenname'], ret, 'GIVENNAME', required=True)
        self.takeone(part, 'surname', ret, 'SURNAME', required=True)
        self.takeone(part, 'partnames', ret, 'MIDDLENAME')
        self.takeone(part, 'prefix', ret, 'PREFIX')
        self.takeone(part, 'suffix', ret, 'SUFFIX')
        self.takeone(part, 'email', ret, 'EMAIL', required=True)
        ret['FULLNAME'] = ret['GIVENNAME'] + ' ' + ret['SURNAME']

        return {'data': ret, 'roles': roles}
