# Radiant - Message Gateway - Oracle Connector

import cx_Oracle

from .timer import Timer
from .message import EQNMs

def cursor_desc_to_col_list(desc):
    """
    Converts output of cx_Oracle.Cursor.description into a list of column names
    """
    return list(map(lambda x: x[0], desc))

DEFAULT_COLUMN_SEQNO='FIXME COLUMN SECNO'
DEFAULT_COLUMN_EQNM='FIXME COLUMN EQNM'
DEFAULT_COLUMN_PARM_NAME='FIXME COLUMN PARM NAME'
DEFAULT_COLUMN_PARM_VALUE='FIXME COLUMN PARM VALUE'

class OracleGateway:

    def __init__(self, logger, dsn, user, password,
            query_unhandled_events, query_by_eqnm, query_by_range, update_status_ind,
            column_seqno = DEFAULT_COLUMN_SEQNO,
            column_eqnm = DEFAULT_COLUMN_EQNM,
            column_parm_name = DEFAULT_COLUMN_PARM_NAME,
            column_parm_value = DEFAULT_COLUMN_PARM_VALUE,
            dbreadonly=False):
        """
        Initialize Oracle Gateway object from configuration
        """

        timer = Timer()

        self.logger = logger

        # Parse General Options
        self.readonly = dbreadonly

        # Establish Connection
        self.dsn = dsn
        self.logger.debug('Oracle DSN:{}'.format(self.dsn))
        self.logger.debug('Oracle User: {}'.format(user))
        self.conn = cx_Oracle.connect(user, password, self.dsn)

        # Configure Queries
        self.cursor_query_unhandled_events = self.conn.cursor()
        self.cursor_query_unhandled_events.prepare(query_unhandled_events)
        self.logger.debug('Prepared cursor_query_unhandled_events: {}'.format(
                self.cursor_query_unhandled_events.statement))

        self.cursor_query_by_eqnm = self.conn.cursor()
        self.cursor_query_by_eqnm.prepare(query_by_eqnm)
        self.logger.debug('Prepared cursor_query_by_eqnm: {}'.format(
                self.cursor_query_by_eqnm.statement))

        self.cursor_query_by_range = self.conn.cursor()
        self.cursor_query_by_range.prepare(query_by_range)
        self.logger.debug('Prepared cursor_query_by_range: {}'.format(
                self.cursor_query_by_range.statement))

        self.cursor_update_status_ind = self.conn.cursor()
        self.cursor_update_status_ind.prepare(update_status_ind)
        self.logger.debug('Prepared cursor_update_status_ind: {}'.format(
                self.cursor_update_status_ind.statement))

        # Configure Columns
        self.col_seqno = column_seqno
        self.col_eqnm_code = column_eqnm
        self.col_parm_name = column_parm_name
        self.col_parm_value = column_parm_value

        self.modules = {}

        # Configure Message Resolvers By EQNM
        self.logger.info('Oracle connection to {} as user {} established in {}s'.format(self.dsn, user, timer.done()))

    def register_eqnm(self, eqnm, query, parameters):
        """
        Register an EQNM query and paramters
        """
        eqnm = eqnm.upper()
        cursor = self.conn.cursor()
        cursor.prepare(query)
        self.logger.debug('Prepared {} resolution cursor: {}'.format(eqnm, cursor.statement))
        self.modules[eqnm] = {
                'cursor': cursor,
                'parameters': parameters}

    def process_event_cursor(self, cursor):

        cols = cursor_desc_to_col_list(cursor.description)

        seqno_idx = cols.index(self.col_seqno)
        eqnm_idx  = cols.index(self.col_eqnm_code)
        name_idx  = cols.index(self.col_parm_name)
        value_idx = cols.index(self.col_parm_value)

        last_seqno = -1

        event = {}

        for row in cursor:

            if row[seqno_idx] != last_seqno:
                if last_seqno != -1:
                    yield event
                last_seqno = row[seqno_idx]
                event = {'seqno': row[seqno_idx], 'eqnm': row[eqnm_idx], 'params': {}}

            event['params'][row[name_idx]] = row[value_idx]

        if last_seqno != -1:
            yield event

    def get_events_sample_by_eqnm(self, eqnm, offset, limit):
        """
        Return set of events that match the given eqnm
        """

        self.logger.debug('Getting events by eqnm {} rnum > {} and rnum <= {}'.format(eqnm, offset, offset+limit))
        self.cursor_query_by_eqnm.execute(None, {'EQNM': eqnm, 'ROWMIN': offset, 'ROWMAX': offset+limit})

        return self.process_event_cursor(self.cursor_query_by_eqnm)


    def get_unhandled_events(self, offset, limit):
        """
        Return current set of unhandled events in terms of the information
        necessary to build a call to a stored procedure
        """

        self.logger.debug('Getting unhandled events rnum > {} and rnum <= {}'.format(offset, offset+limit))
        self.cursor_query_unhandled_events.execute(None, {'ROWMIN': offset, 'ROWMAX': offset+limit})

        return self.process_event_cursor(self.cursor_query_unhandled_events)

    def get_events_by_range(self, first, last):
        """
        Return all events with first <= messageid < last
        """

        self.logger.debug('Getting all events where {} <= msgid < {}'.format(first, last))
        self.cursor_query_by_range.execute(None, {'FIRST': first, 'LAST': last})

        return self.process_event_cursor(self.cursor_query_by_range)

    def is_valid_event(self, event):

        if event['eqnm'] not in self.modules:
            self.logger.debug('Found EQNM {} but there is no corresponding Event module activated'.format(event['eqnm']))
            return False

        return True

    def get_message(self, event):

        timer = Timer()

        if not self.is_valid_event(event):
            return None

        cursor = self.modules[event['eqnm']]['cursor']
        parameters = self.modules[event['eqnm']]['parameters']

        call_params = { key:(event['params'][key] if key in event['params'] else None) for key in parameters}

        self.logger.debug('Got {}'.format(call_params))

        # Bug #1: Calling f_get_section with CREATEALL as specified in the table causes
        # an error "ORA-14551: cannot perform a DML operation inside a query".  Calling with
        # CREATE instead seems to work.  Notify that this has happened and replace CREATEALL
        # with CREATE.  Wrap in try/except because PARAMETER1 is not in all possible call_params.
        try:
            if call_params['PARAMETER1'] == 'CREATEALL':
                self.logger.warn('BUG WORKED AROUND: PARAMETER1 was CREATEALL, we are forcing it to be CREATE instead')
                call_params['PARAMETER1'] = 'CREATE'
        except:
            pass

        self.logger.debug('Calling {} with parameters {}'.format(cursor.statement, call_params))
        
        cursor.execute(None, call_params)

        self.logger.debug('Data acquired for {} {} in {}s'.format(
            event['eqnm'], event['seqno'], timer.done()))

        return cursor.fetchall()

    def mark_seqno_status(self, seqno, status):

        if status not in [0,1,2,3,9]:
            raise ValueError('status_ind can only be 0,1,2,3,9, got {}'.format(status))

        self.cursor_update_status_ind.execute(None, {'SEQNO': seqno, 'STATUS': status})

        rows = self.cursor_update_status_ind.rowcount
        self.logger.debug('Update {} with status {}: {} rows affected'.format(seqno, status, rows))
        if rows != 1:
            raise RuntimeError('Attempt to mark seqno {} with status {} affected {} rows; expected 1'.format(seqno, status, rows))

        self.conn.commit()

        return rows

    def mark_processing(self, event):

        if not self.is_valid_event(event):
            return None

        if self.readonly:
            return None

        self.logger.debug('Marking event {} as processing (1)'.format(event['seqno']))
        self.mark_seqno_status(event['seqno'], 1)

    def mark_unprocessed(self, event):

        if not self.is_valid_event(event):
            return None

        if self.readonly:
            return None

        debug.logger.info('Marking event {} as unprocessed (0)'.format(event['seqno']))
        self.mark_seqno_status(event['seqno'], 0)

    def mark_processed(self, event):

        if not self.is_valid_event(event):
            return None

        if self.readonly:
            return None

        self.logger.debug('Marking event {} as processed (2)'.format(event['seqno']))
        self.mark_seqno_status(event['seqno'], 2)

    def mark_wontprocess(self, event):

        if self.readonly:
            return None

        self.logger.debug('Marking event {} as wontprocess (3)'.format(event['seqno']))
        self.mark_seqno_status(event['seqno'], 3)

    def mark_failed(self, event):

        if self.readonly:
            return None

        self.logger.debug('Marking event {} as failed(9)'.format(event['seqno']))
        self.mark_seqno_status(event['seqno'], 9)
