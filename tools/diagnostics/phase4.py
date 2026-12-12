"""Passive IPv4 observation of one Narwal service. No packet output."""
import argparse
import ipaddress
import json
import logging
import re
import socket
import sys

logging.getLogger("scapy").setLevel(logging.CRITICAL)
from scapy.all import DNS, IP, TCP, UDP, conf, sniff

SERVICE = b"_narwal_sweeper._tcp.local."


def records(section, count):
    # Debian Scapy 2.5 chains records, newer releases use lists.
    if isinstance(section, list):
        yield from section[:64]
    else:
        for _ in range(min(count or 0, 64)):
            yield section
            section = section.payload


class Observation:
    def __init__(self, ip, suffix):
        self.ip = ip
        self.name = b"_app_wss_server_" + suffix.lower().encode() + b"." + SERVICE
        self.targets = set()
        self.addresses = {}
        self.stats = dict(service_seen=False, srv_9002=False, other_port=False,
                          withdrawal_seen=False, parse_errors=0, syn_to_robot=0,
                          synack_from_robot=0, reset_from_robot=0, other_tcp=0)

    def consume(self, packet):
        try:
            self.observe(packet)
        except Exception:
            self.stats["parse_errors"] += 1

    def observe(self, packet):
        if IP not in packet:
            return
        net = packet[IP]
        if TCP in net:
            t = net[TCP]
            flags = int(t.flags)
            if net.src == self.ip and t.sport == 9002:
                key = ("reset_from_robot" if flags & 4 else
                       "synack_from_robot" if flags & 18 == 18 else "other_tcp")
            elif net.dst == self.ip and t.dport == 9002:
                key = "syn_to_robot" if flags & 18 == 2 else "other_tcp"
            else:
                return
            self.stats[key] += 1
            return
        if UDP not in net or net[UDP].sport != 5353:
            return
        msg = DNS(bytes(net[UDP].payload))
        if not msg.qr:
            return
        for field in ("an", "ar", "ns"):
            for rr in records(getattr(msg, field), getattr(msg, field + "count")):
                name = rr.rrname.lower()
                if rr.type == 1 and name.startswith(b"narwal_") and name.endswith(b".local."):
                    if rr.ttl and len(self.addresses) < 256:
                        self.addresses.setdefault(name, set()).add(rr.rdata)
                if not ((rr.type == 33 and name == self.name) or
                        (rr.type == 12 and name == SERVICE and rr.rdata.lower() == self.name)):
                    continue
                if not rr.ttl:
                    self.stats["withdrawal_seen"] = True
                    continue
                self.stats["service_seen"] = True
                if rr.type == 33:
                    self.stats["srv_9002" if rr.port == 9002 else "other_port"] = True
                    if rr.port == 9002:
                        self.targets.add(rr.target.lower())

    def report(self):
        ips = set()
        for host in self.targets:
            ips.update(self.addresses.get(host, ()))
        match = ("unknown" if not ips else "multiple" if len(ips) > 1 else
                 "match" if self.ip in ips else "different")
        return dict(self.stats, advertised_ipv4=match)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--interface", required=True)
    p.add_argument("--robot", required=True, type=ipaddress.IPv4Address)
    p.add_argument("--suffix", required=True)
    p.add_argument("--state", choices=["idle", "app-open", "same-vlan"], required=True)
    p.add_argument("--seconds", type=int, default=90)
    a = p.parse_args()
    if not re.fullmatch("[a-zA-Z0-9]{6}", a.suffix) or not 1 <= a.seconds <= 600:
        p.error("Expected six service suffix characters and 1-600 seconds")
    obs = Observation(str(a.robot), a.suffix)
    try:
        socket.if_nametoindex(a.interface)
        conf.use_pcap = True
        if not conf.use_pcap:
            raise RuntimeError()
        rule = f"ip and (udp src port 5353 or (host {a.robot} and tcp port 9002))"
        sniff(iface=a.interface, filter=rule, promisc=False, store=False,
              prn=obs.consume, timeout=a.seconds)
    except Exception:
        print('{"error":"check_interface_libpcap_and_capture_permissions"}')
        return 2
    print(json.dumps(dict(schema=4, state=a.state, seconds=a.seconds, **obs.report())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
