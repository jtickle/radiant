# Radiant - AMQP Adapter

import pika
import json
import ssl

BLOCKED_CONNECTION_TIMEOUT = 30
AMQP_DEFAULT_PORT=5672
AMQP_TLS_DEFAULT_PORT=5671
DEFAULT_EXCHANGE_TYPE='fanout'

def parse_host(hostport, ssl=False):
    """
    Parses a string formatted like host:port.  Always returns host, port.
    host will be the entire string or the portion before :
    port will be the default AMQP(S) port (depending on value of 'ssl' kwarg) or the portion
    of the string after :
    """

    parts = hostport.split(':')
    if len(parts) > 1:
        port = parts[1]
    else:
        if ssl:
            port = AMQP_TLS_DEFAULT_PORT
        else:
            port = AMQP_DEFAULT_PORT
    host = parts[0]
    return host, port

class Amqp:

    def __init__(self, logger, host=None, user=None, password=None,
            virtual_host=None, cafile=None, certfile=None, keyfile=None):
        """
        Initialize a new AMQP Adapter for Radiant module communication
        """
        self.logger = logger

        self.hosts = []
        self.hostidx = 0
        if host:
            self.hosts = host.split(' ')
        else:
            logger.warning('AMQP was requested but no connection was configured. ' +
                    'This is fine for testing but useless in production.')

        self.credentials = None
        if user:
            self.credentials = pika.PlainCredentials(user, password)

        self.virtual_host = virtual_host

        self.sslcontext = None
        if certfile:
            self.sslcontext = ssl.create_default_context(cafile=cafile)
            self.sslcontext.load_cert_chain(certfile, keyfile)

        self.producers = {}
        self.consumers = {}
        self.connection = None

    def add_producer(self, producer, exchange):
        if self.connected():
            raise RuntimeError('AMQP is connected, cannot add producers')
        if producer in self.producers:
            raise ValueError('producer {} is already configured'.format(producer))
        self.producers[producer] = {'exchange': exchange}

    def add_consumer(self, consumer, exchange, queue, callback):
        if self.connected():
            raise RuntimeError('AMQP is connected, cannot add consumers')
        if consumer in self.consumers:
            raise ValueError('consumer {} is already configured'.format(consumer))
        self.consumers[consumer] = {'exchange': exchange, 'queue': queue,
                'callback': callback}

    def connected(self):
        return self.connection and self.connection.is_open

    def _build_connection_parameters(self, hostport):
        # Parse host:port
        host, port = parse_host(hostport, self.sslcontext is not None)

        # Build connection parameters from configuration
        conparms = {'host': host, 'port': port,
                'blocked_connection_timeout': BLOCKED_CONNECTION_TIMEOUT}
        if self.virtual_host:
            conparms['virtual_host'] = self.virtual_host
        if self.sslcontext:
            conparms['ssl_options'] = pika.SSLOptions(self.sslcontext, host)
        self.logger.info('Connecting to AMQP{} {}:{} as {}'.format(
            "S" if self.sslcontext else "", host, port,
            self.credentials.username if self.credentials else "guest"))
        if self.credentials:
            conparms['credentials'] = self.credentials

        return pika.ConnectionParameters(**conparms)

    def _connect_setup_chan(self, hostport):
        # Establish AMQP Connection
        self.connection = pika.BlockingConnection(self._build_connection_parameters(hostport))
        # Obtain AMQP Channel with prefetch 1 - we prioritize accuracy over performance
        self.channel = self.connection.channel()
        self.channel.basic_qos(prefetch_count = 1)
        self.channel.confirm_delivery()

    def connect(self):

        # If already connected, close and reconnect
        if self.connected():
            self.connection.close()

        # Get the list of hosts to try
        # Start form current chost index and loop around
        tryhosts = [self.hosts[(x + self.hostidx) % len(self.hosts)] for x in range(0, len(self.hosts))]
        lasterr = None

        # Loop over configured hosts and try to connect to each once until a success
        for i, hostport in enumerate(tryhosts):
            try:
                # Perform AMQP connection
                self._connect_setup_chan(hostport)

                # Connect Producers
                for name, producer in self.producers.items():
                    self.channel.exchange_declare(producer['exchange'],
                            exchange_type=DEFAULT_EXCHANGE_TYPE,
                            durable=True, auto_delete=False)

                # Connect Consumers
                for name, consumer in self.consumers.items():
                    self.channel.exchange_declare(consumer['exchange'],
                            exchange_type=DEFAULT_EXCHANGE_TYPE,
                            durable=True, auto_delete=False)
                    self.channel.queue_declare(consumer['queue'],
                            durable=True, auto_delete=False)
                    self.channel.queue_bind(consumer['queue'],
                            consumer['exchange'])
                    consume_fn = lambda w,x,y,z: self.consume(name, consumer, w,x,y,z)
                    self.channel.basic_consume(consumer['queue'], consume_fn,
                            auto_ack=False)

                # Store last successfully connected host index
                self.hostidx = i

                # Call post-connect handlers
                return

            except pika.exceptions.AuthenticationError:
                raise
            except pika.exceptions.AMQPConnectionError as e:
                self.logger.error('Could not connect to {}: {}'.format(hostport, e))
                lasterr = e

        raise lasterr

    def consume(self, name, consumer, channel, method_frame, header_frame, body):

        delivery_tag = method_frame.delivery_tag
        exchange = method_frame.exchange
        queue = consumer['queue']
        fn = consumer['callback']

        msg = json.loads(body)

        self.logger.debug('Processing LDI message {}:{}:{}'.format(exchange, queue, msg['seqno']))
        fn(msg)
        channel.basic_ack(delivery_tag)
        self.logger.debug('Processed and acked LDI message {}:{}:{}'.format(exchange, queue, msg['seqno']))

    def publish(self, producer, data):
        """
        Publish a message to the named producer
        """
        msg = json.dumps(data)
        exchange = self.producers[producer]['exchange']
        seqno = data['seqno']
        key = data['eqnm']
        mid = "{}:{}:{}".format(exchange, key, seqno)

        try:
            self.channel.basic_publish(exchange=exchange,
                    routing_key=key,
                    body=msg,
                    mandatory=True,
                    properties=pika.BasicProperties(content_type='application/json',delivery_mode=2))
            self.logger.info('Message {} was published'.format(mid))
            return True
        except pika.exceptions.UnroutableError:
            self.logger.warning('Message {} was unroutable'.format(mid))
            return False
        except pika.exceptions.NackError:
            self.logger.warning('Message {} received Nack'.format(mid))
            return False

    def consume_loop(self):
        """
        Run loop for consumer-driven application
        """
        self.logger.info('Starting AMQP Consumer Loop')
        while True:
            try:
                self.channel.start_consuming()
            except KeyboardInterrupt:
                self.logger.info('Stopping AMQP Consumer Loop by User Request, break again to shutdown uncleanly')
                self.channel.stop_consuming()
                self.connection.close()
                break

        self.logger.info('AMQP Consumer Loop Stopped')
