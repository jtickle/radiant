# Message Gateway for Radiant - handle LDI data

from collections import OrderedDict

from . import asrt

class Node:

    def __init__(self, tag):

        self.tag = tag
        self.attrs = OrderedDict()
        self.children = []

    def walk(self):

        yield "tag:   " + self.tag
        yield "attrs: " + ','.join(["{}={}".format(k,v) for k,v in self.attrs.items()])
        for i,c in enumerate(self.children):
            for j in c.walk():
                yield "{:4}: {}".format(i,j)

    def __str__(self):

        return "tag: {}\nattrs: {}\nchildren: {}".format(self.tag, str(self.attrs), str(self.children))

    def get_path(self, path):

        if len(path) == 0:
            return self
        else:
            for child in reversed(self.children):
                if child.tag == path[0]:
                    return child.get_path(path[1:])

        child = Node(path[0])
        self.children.append(child)
        return child.get_path(path[1:])

    def create_path(self, path, howmany=0):
        base = -1 - howmany

        if len(path) < howmany + 1:
            raise ValueError("Path should have at least one element, got {}".format(path))

        node = self.get_path(path[:base])
        while base < 0:
            child = Node(path[base])
            node.children.append(child)
            node = child
            base += 1
        return node

class LDIEvent:

    def __init__(self, logger, eqnm, cfg):

        self.logger = logger
        self.cfg = cfg
        self.eqnm = eqnm

    def key_to_path_att(self, key, strip=0):
        
        path = key.lower().split('.')

        if 'att' in path:

            attidx = path.index('att')

            return path[strip:attidx], path[attidx + 1]

        return path[strip:], None

    def kv_validation(self, root, key, val):
        """
        Perform configured data validation on a key value pair
        """
        cfg = self.cfg

        # Make sure key is configured, erroneous otherwise
        if key not in cfg:
            asrt.unexpected(key, val)

        self.logger.debug('VALIDATION: Configuration {} found as {}'.format(key, cfg[key]))

        # Validate value type, if configured
        ctk = key + "_type"
        if ctk in cfg:
            asrt.bycfg(cfg[ctk], key, val)
            self.logger.debug('VALIDATION: Configuration {} passed type check {}'.format(ctk, cfg[ctk]))

        # Validate value, if configured
        cvk = key + "_value"
        if cvk in cfg:
            asrt.equals(key, val, cfg[cvk])
            self.logger.debug('VALIDATION: Configuration {} passed value check {}'.format(cvk, cfg[cvk]))

        # Validate values in list, if configured
        clk = key + "_list"
        if clk in cfg:
            asrt.inlist(key, val, list(cfg[clk].split(',')))
            self.logger.debug('VALIDATION: Configuration {} passed list check {}'.format(clk, cfg[clk]))

    def kv_transform(self, key, val):
        """
        Use configuration to transform XML path
          _skip means it should not be emitted in XML
          _keep means just use the key specified from the DB results
            _keep takes an integer parameter specified like this: "_keep 2":
            which is how many prefix elements to strip off, so the "_keep 2"
            example would strip off the first two elements.
          _keepif means keep the element only if value is in list
            _keepif takes >=1 parameters.  The first parameter has exactly
            the same behavior as the parameter to _keep.  The remaining
            parameters are compared to the value and if any match, it is kept;
            otherwise, it is the same behavior as _skip
          Any other parameter specifies a verbatim alternate XML path.
        """
        cfg = self.cfg

        # Handle _skip
        if cfg[key] == '_skip':
            self.logger.debug('TRANSFORM: SKIP because configuration for {} was _skip'.format(key))
            return False, None, None

        # Handle _keepif
        if cfg[key][0:8] == '_keepif ':
            keepif = cfg[key].split(' ')
            if len(keepif) < 3:
                raise RuntimeError('Bad config: {} = {}, expected "_keepif N V [V...]'.format(key, cfg[key]))
            else:
                strip = int(keepif[1])
                keep = False
                for v in keepif[2:]:
                    if val == v:
                        keep = True
                        break
                if not keep:
                    self.logger.debug('TRANSFORM: SKIP because value {} was not found in {}'.format(val, cfg[key]))
                    return False, None, None

                self.logger.debug('TRANSFORM: KEEP because {} passed {}'.format(val, cfg[key]))
                path, att = self.key_to_path_att(key, strip)
                return True, path, att

        # Handle _keep
        if cfg[key][0:6] == '_keep ':
            keep = cfg[key].split(' ')
            if len(keep) < 2:
                raise RuntimeError('Bad config: {} = {}, expected "_keep N"'.format(key, cfg[key]))
            else:
                strip = int(keep[1])

            self.logger.debug('TRANSFORM: KEEP because configuration for {} was {}'.format(key, cfg[key]))
            path, att = self.key_to_path_att(key, strip)
            return True, path, att

        self.logger.debug('TRANSFORM: KEEP because default, config for {} was {}'.format(key, cfg[key]))
        path, att = self.key_to_path_att(cfg[key])
        return True, path, att

    def kv_apply(self, root, key, val, path, att):
        """
        Apply the validated and transformed key/value to the XML data structure 'root'
        """
        cfg = self.cfg

        # Get or create the node and/or parents
        cck = key + '_create'
        if cck in cfg:
            self.logger.debug('APPLY: {} config found, creating {} parents'.format(cck, int(cfg[cck])))
            node = root.create_path(path, howmany=int(cfg[cck]))
        elif att is None:
            self.logger.debug('APPLY: {} was not attribute, creating 1 parent'.format(key))
            node = root.create_path(path)
        else:
            self.logger.debug('APPLY: {} was an attribute without _create config, getting existing node'.format(key))
            node = root.get_path(path)

        # Set the value for text or attribute
        if att is None:
            node.text = val
            self.logger.debug('APPLY: {} is text node with value {}'.format(key, val))
        else:
            node.attrs[att] = val
            self.logger.debug('APPLY: {} is attribute with key {} value {}'.format(key, att, val))

    def kv_embellish_pre_apply(self, root, key, val):
        """
        Add data to the XML that didn't directly come from the key/value
        """
        cfg = self.cfg

        cak = key + '_add_before'
        if cak in cfg:
            add = cfg[cak].split(' ')
            path,att = self.key_to_path_att(add[0])
            node = root.create_path(path)
            node.text = ' '.join(add[1:])
            self.logger.debug('EMBELLISH: {} configured, added {}:{} before {}'.format(cak, path, node.text, key))

    def handle_kv(self, root, key, val):
        """
        Handle an arbitrary, configured key-value pair
        """
        cfg = self.cfg

        self.logger.debug('HANDLING: {}:{}'.format(key, val))

        # Perform any configured data validation
        self.kv_validation(root, key, val)

        # Translate key/value to XML/attr/value or skip
        keep, path, att = self.kv_transform(key, val)

        # Return if the instruction is to skip
        if not keep:
            return
        self.logger.debug('HANDLE: {} transformed to path {} att {} val {}'.format(key, path, att, val))

        # Perform any data embellishments pre-apply
        self.kv_embellish_pre_apply(root, key, val)

        # Apply transformed key/val to data structure
        self.kv_apply(root, key, val, path, att)

    def convert(self, data):

        root = Node(self.cfg['_ROOT_TAG'])

        for key, val in data:
            self.handle_kv(root, key, val.strip())

        return root
