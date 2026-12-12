import unittest
import json
from scapy.all import DNS, DNSRR, DNSRRSRV, IP, UDP, TCP
from phase4 import Observation, SERVICE

IP1 = "192.168.1.10"
IP2 = "192.168.1.11"
HOST = b"NARWAL_abcdef.local."
NAME = b"_app_wss_server_abcdef." + SERVICE


class Tests(unittest.TestCase):
    def setUp(self):
        self.o = Observation(IP1, "abcdef")

    def send(self, *rr):
        chain = rr[0]
        for r in rr[1:]:
            chain = chain / r
        dns = DNS(qr=1, qd=None, an=chain, ancount=len(rr))
        self.o.consume(IP(bytes(IP(src=IP1, dst="224.0.0.251")/UDP(sport=5353,dport=5353)/dns)))

    def srv(self, name=NAME, port=9002, ttl=60):
        return DNSRRSRV(rrname=name, target=HOST, port=port, ttl=ttl)

    def addr(self, ip=IP1):
        return DNSRR(rrname=HOST, type="A", rdata=ip, ttl=60)

    def test_match(self):
        self.send(self.srv(), self.addr())
        self.assertEqual(self.o.report()["advertised_ipv4"], "match")
        for s in (IP1, "abcdef", "NARWAL"):
            self.assertNotIn(s, json.dumps(self.o.report()))

    def test_change(self):
        self.send(self.addr(IP2))
        self.send(self.srv())
        self.assertEqual(self.o.report()["advertised_ipv4"], "different")
        self.send(self.addr())
        self.assertEqual(self.o.report()["advertised_ipv4"], "multiple")

    def test_other(self):
        self.send(self.srv(name=b"other."+SERVICE), self.addr())
        self.assertFalse(self.o.report()["service_seen"])

    def test_withdraw(self):
        self.send(self.srv(ttl=0))
        self.assertTrue(self.o.report()["withdrawal_seen"])
        self.assertFalse(self.o.report()["srv_9002"])

    def test_port(self):
        self.send(self.srv(port=80), self.addr())
        self.assertEqual(self.o.report()["advertised_ipv4"], "unknown")
        self.assertTrue(self.o.report()["other_port"])

    def test_tcp(self):
        self.o.consume(IP(dst=IP1)/TCP(dport=9002, flags="S"))
        for flags in ("SA","RA","A"):
            self.o.consume(IP(src=IP1)/TCP(sport=9002, flags=flags))
        self.o.consume(IP(src=IP2)/TCP(sport=9002, flags="RA"))
        for key in ("syn_to_robot","synack_from_robot","reset_from_robot","other_tcp"):
            self.assertEqual(self.o.report()[key], 1)
