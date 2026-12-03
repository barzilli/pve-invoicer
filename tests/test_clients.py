from pve_invoicer.clients import Guest, ProxmoxClient, disk_bytes
from pve_invoicer.config import ProxmoxConfig


class FakeResponse:
    status_code = 200

    def __init__(self, data):
        self._data = data

    def json(self):
        return {"data": self._data}


class FakeSession:
    def __init__(self, answers):
        self.headers, self.answers, self.calls = {}, answers, []

    def get(self, url, params=None, timeout=None, verify=None):
        self.calls.append((url, params))
        return FakeResponse(self.answers[url.split("/api2/json", 1)[1]])


def test_inventory_and_rrddata_requests():
    session = FakeSession({
        "/cluster/resources": [
            {"id": "qemu/100", "type": "qemu", "node": "pve1", "vmid": 100, "name": "web", "status": "running",
             "maxcpu": 2, "maxmem": 4294967296, "maxdisk": 53687091200},
            {"id": "lxc/101", "type": "lxc", "node": "pve2", "vmid": 101, "name": "db", "status": "stopped",
             "template": 0},
        ],
        "/nodes/pve2/lxc/101/rrddata": [{"time": 1763510400, "maxcpu": 1, "maxmem": 1073741824, "maxdisk": 1}],
    })
    pve = ProxmoxClient(ProxmoxConfig("https://pve:8006", "billing@pve!inv", "secret"), session=session)
    guests = pve.list_guests()
    assert guests == [
        Guest("qemu/100", "pve1", 100, "qemu", "web", False, "running"),
        Guest("lxc/101", "pve2", 101, "lxc", "db", False, "stopped"),
    ]
    assert session.headers["Authorization"] == "PVEAPIToken=billing@pve!inv=secret"
    assert pve.rrddata(guests[1], "hour")[0]["maxcpu"] == 1
    assert session.calls[-1] == ("https://pve:8006/api2/json/nodes/pve2/lxc/101/rrddata",
                                 {"timeframe": "hour", "cf": "AVERAGE"})


def test_disk_bytes_sums_all_disks():
    vm = {
        "boot": "order=scsi0;ide2", "scsihw": "virtio-scsi-single", "memory": "4096",
        "scsi0": "local-lvm:vm-100-disk-0,iothread=1,size=32G",
        "scsi1": "local-lvm:vm-100-disk-1,size=1T",
        "sata0": "/dev/disk/by-id/ata-WDC_X,size=1953514584K",
        "virtio3": "ceph:vm-100-disk-2,size=1.5G",
        "efidisk0": "local-lvm:vm-100-disk-3,efitype=4m,pre-enrolled-keys=1,size=4M",
        "tpmstate0": "local-lvm:vm-100-disk-4,size=4M,version=v2.0",
        "ide2": "local:iso/debian-12.iso,media=cdrom,size=628M",
        "ide0": "none,media=cdrom",
        "unused0": "local-lvm:vm-100-disk-9,size=50G",
        "net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0,size=99G",  # not a disk key
    }
    gib = 1 << 30
    assert disk_bytes("qemu", vm) == 32 * gib + 1024 * gib + 1953514584 * 1024 + int(1.5 * gib) + 8 * (1 << 20)
    ct = {"rootfs": "local-lvm:vm-101-disk-0,size=8G", "mp0": "local-lvm:vm-101-disk-1,mp=/srv,size=100G",
          "mp1": "/mnt/host-data,mp=/data", "unused0": "local-lvm:vm-101-disk-2,size=20G"}
    assert disk_bytes("lxc", ct) == 108 * gib
    assert disk_bytes("qemu", {}) == 0
