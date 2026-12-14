"""Single-machine first observation. Own only a port reservation and our session.

No service discovery, server takeover or claim about remote clients. The driver
binding is responsible for the actual selected transport and helper witnesses.
"""
from contextlib import contextmanager
import hashlib
import json
import socket
import os
import re
import subprocess
import time
from urllib.parse import quote

from .guest_baseline import _remaining
from .station_deployment import CLEANUP_SECONDS


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _idle(port, end):
    # Both families. Never issue HTTP to somebody else's listener. lsof's
    # empty selection is a veto check, not proof of device-side absence.
    result = subprocess.run(
        ['/usr/sbin/lsof', '-nP', '-a', '-iTCP:' + str(port), '-sTCP:LISTEN', '-Fp'],
        capture_output=True, env={'LC_ALL':'C'}, timeout=_remaining(end))
    _remaining(end)
    _require(not result.stderr and result.returncode == 1 and not result.stdout,
             'local_listener_busy_or_unknown')


def _no_collision(raw, serial, port):
    # Host metadata only. Never retain other rows or query any guest.
    if not raw:
        return
    _require(raw.endswith(b'\n'), 'local_forward_incomplete')
    for row in raw[:-1].split(b'\n'):
        _require(re.fullmatch(rb'[!-~]+ [!-~]+ [!-~]+',row),'local_forward_incomplete')
        target,local,_=row.split(b' ')
        _require(target not in (serial.encode('ascii'),b'(reverse)',b'unknown',b'(null)')
                 and local!=f'tcp:{port}'.encode('ascii'),'local_forward_conflict')


def check_forwards(serial,port,end,stable):
    from .qt_adb_release import official_qt_adb
    from .mac_guest_preflight import _peer
    from .recovery_listener import _listener
    from .guest_baseline import _recv
    stable()
    _remaining(end)
    status,listener=_listener(end)
    _require(status=='loopback_visible','local_forward_owner_unknown')
    with official_qt_adb() as (image,unchanged):
        stable()
        with socket.create_connection(('127.0.0.1',5037),_remaining(end)) as sock:
            _require(_peer(sock,os.fstat(image.fileno()),end)==listener[0]
                     and _listener(end)==(status,listener),'local_forward_owner_changed')
            unchanged()
            stable()
            sock.settimeout(_remaining(end))
            sock.sendall(b'0011host:list-forward')
            _require(_recv(sock,4,end)==b'OKAY','local_forward_unavailable')
            length=_recv(sock,4,end)
            _require(re.fullmatch(b'[0-9A-Fa-f]{4}',length) and int(length,16)<=16384,
                     'local_forward_incomplete')
            raw=_recv(sock,int(length,16),end) if int(length,16) else b''
            sock.settimeout(_remaining(end))
            _require(not sock.recv(1),'local_forward_incomplete')
            _no_collision(raw,serial,port)
            unchanged()
            _require(_listener(end)==(status,listener),'local_forward_owner_changed')
            stable()
            _remaining(end)


class LocalFirstSession:
    """One original lease, one fixed intent, no retry of either write."""
    def __init__(self, profile, limits, lease, intent, end):
        self.profile, self.limits, self.intent = profile, limits, intent
        self.lease, self.key = lease, lease.verification_key
        self.end = end
        self.port = profile['system_port']
        self.phase = 'new'
        self.session = None
        self.http = None
        self.reservation = None

    def check(self):
        from .driver_session import once_intent
        _require(self.profile.get('_initial_only') is True and self.intent and
                 once_intent(self.profile, self.limits) == self.intent and
                 self.lease.key == hashlib.sha256(self.profile['serial'].encode()).hexdigest()
                 and self.key and self.key == self.lease.verification_key
                 and self.lease.acquired and not self.lease.finished,
                 'local_first_binding_changed')
        self.lease.check_station()
        _remaining(self.end - CLEANUP_SECONDS)

    @contextmanager
    def reserve(self):
        _require(self.phase == 'new' and type(self.port) is int and
                 1024 <= self.port <= 65535 and self.port not in (4723,5037),
                 'local_first_port')
        self.phase = 'reserving'
        self.lease.bind_station()
        self.check()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
            # The detached driver uses inherited streams, never a TCP forward.
            # Bind but do not listen. No reuse flags, no remove-forward.
            held.bind(('127.0.0.1', self.port))
            self.reservation = held
            self._conflicts()
            self.phase = 'reserved'
            try:
                yield self
            finally:
                self.reservation = None

    def _conflicts(self):
        for port in (4723, self.port):
            self.check()
            _idle(port, self.end - CLEANUP_SECONDS)
        self.check()
        _require(self.reservation.getsockname() == ('127.0.0.1', self.port),
                 'local_first_port_changed')

    def create(self, http, caps):
        from .driver_session import session_inputs
        _require(self.phase == 'reserved' and self.reservation is not None and
                 caps == session_inputs(self.profile, self.limits)[2] and
                 http.used == 0 and http.limit == self.limits['max_actions'] and
                 http.lifecycle_end <= self.end and http.peer_bridge is not None and
                 callable(http.accepted_peer) and callable(http.resource_guard),
                 'local_first_session_binding')
        self._conflicts()
        self.http = http
        self.phase = 'creating'
        http.first_scope = self
        response = http.request('POST','/session',{'capabilities':{
            'alwaysMatch':caps,'firstMatch':[{}]}},category='recovery')
        value = response.get('value') if type(response) is dict else None
        sid = value.get('sessionId') if type(value) is dict else None
        _require(type(sid) is str and sid and sid not in ('.','..') and
                 '/' not in sid and '\\' not in sid, 'session_identity_missing')
        self.session = '/session/' + quote(sid, safe='')
        self.phase = 'created'
        return response

    def authorize(self, http, method, route, payload, category, cleanup):
        """Validate the serialized dispatch, not just the high-level task."""
        from .ui_elements import FIELDS
        from .driver_session import session_inputs
        _require(self.http is http and self.reservation is not None,
                 'local_first_session_binding')
        if cleanup:
            _require(self.phase == 'deleting' and category == 'cleanup' and method == 'DELETE'
                     and route == self.session and not payload, 'local_first_delete_scope')
            self.phase = 'delete_submitted'
            return
        self.check()
        if http.used == 0:
            _require(self.phase == 'creating' and category == 'recovery',
                     'local_first_create_scope')
            expected = ('POST','/session',{'capabilities':{
                'alwaysMatch':session_inputs(self.profile,self.limits)[2],'firstMatch':[{}]}})
        else:
            _require(self.phase == 'created' and category == 'observation'
                     and 1 <= http.used <= 5, 'local_first_read_scope')
            focus = ('GET',self.session+'/appium/device/current_package',None)
            settings = ('POST',self.session+'/appium/settings',{'settings':{
                'shouldUseCompactResponses':False,
                'elementResponseAttributes':','.join('attribute/'+field for field in FIELDS)}})
            inventory = ('POST',self.session+'/elements',{'using':'-android uiautomator',
                'value':'new UiSelector().packageName('+json.dumps(self.profile['package'])+')'})
            expected = (focus,settings,focus,inventory,focus)[http.used-1]
        verb, path, body = expected
        data = b'' if body is None else json.dumps(body,allow_nan=False,separators=(',',':')).encode()
        _require((method,route,payload)==(verb,path,data), 'local_first_dispatch_scope')

    def delete(self, http, session):
        # Cleanup has its own bounded permit even when observation expired.
        # No fresh discovery or replacement ID. A lost reply stays uncertain.
        _require(self.phase == 'created' and self.reservation is not None and
                 self.http is http and session == self.session and self.lease.acquired
                 and not self.lease.finished and self.lease.verification_key == self.key,
                 'local_first_cleanup_binding')
        self.lease.check_station()
        _remaining(self.end)
        self.phase = 'deleting'
        result = http.request('DELETE', self.session, category='cleanup', cleanup=True)
        exchange = http.cleanup_exchange
        _require(result == {'value':None} and type(exchange) is tuple and len(exchange)==4
                 and exchange[0] == self.session and type(exchange[3]) is int and exchange[3]==200,
                 'driver_cleanup_unverified')
        _remaining(self.end)
        # This is a wire receipt only. SessionWitness and durable lease
        # commit still run after the ManagedAppium process has stopped.
        self.phase = 'delete_received'
        return result
