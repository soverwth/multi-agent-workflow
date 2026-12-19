from pathlib import Path
from datetime import datetime, timezone, timedelta
import subprocess, os, ipaddress, gzip, shutil, sys
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from cryptography.hazmat.primitives import serialization as ser, hashes
from cryptography.hazmat.primitives.asymmetric import rsa
os.chdir(Path(__file__).resolve().parent / 'work' / 'docker7210')
def issue(name, issuer=None, ca=None):
    key=rsa.generate_private_key(65537,2048)
    sub=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now=datetime.now(timezone.utc)
    builder=(x509.CertificateBuilder().subject_name(sub).issuer_name(issuer.subject if issuer else sub)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now-timedelta(days=2)).not_valid_after(now+timedelta(days=90))
        .add_extension(x509.BasicConstraints(ca=not issuer,path_length=None),True))
    if issuer:
        builder=builder.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH if name=="server" else ExtendedKeyUsageOID.CLIENT_AUTH]),True)
    if name=="server":
        builder=builder.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),False)
    return builder.sign(ca or key,hashes.SHA256()),key

def bundle():
    pem=ser.Encoding.PEM
    authority,ca=issue("preview-7210")
    server,priv=issue("server",authority,ca)
    client,secret=issue("client",authority,ca)
    def encode(k): return k.private_bytes(pem,ser.PrivateFormat.TraditionalOpenSSL,ser.NoEncryption())
    tls=Path("tls");tls.mkdir(exist_ok=True)
    (tls/"ca.pem").write_bytes(authority.public_bytes(pem))
    (tls/"cert.pem").write_bytes(client.public_bytes(pem))
    (tls/"key.pem").write_bytes(encode(secret))
    alpine=Path("boot/initramfs-virt")
    init=subprocess.check_output(["tar","-xOf",str(alpine),"init"])
    hook=b"""
mkdir -p "$sysroot"/etc/local.d "$sysroot"/etc/runlevels/default
cp /preview.start "$sysroot"/etc/local.d/
chmod 700 "$sysroot"/etc/local.d/preview.start
ln -sf /etc/init.d/local "$sysroot"/etc/runlevels/default/local
cp /server.pem /server.key /ca.pem /docker.tgz "$sysroot"/
chmod 600 "$sysroot"/server.key
"""
    key=b"# switch over to new root"
    assert key in init
    init=init.replace(key,hook+key)
    with open("preview.initrd","wb") as out:
        with alpine.open("rb") as f:shutil.copyfileobj(f,out)
        def align():out.write(b"\0"*(-out.tell()%4))
        align()
        def cpio(name,data,mode=0o100600):
            size=len(data)
            out.write(b"070701"+b"".join(b"%08x"%i for i in [0,mode,0,0,1,0,size,0,0,0,0,len(name)+1,0]))
            out.write(name.encode()+b"\0");align();out.write(data);align()
        cpio("init",init,0o100755)
        cpio("preview.start",b'#!/bin/sh\nexec >/dev/ttyS0 2>&1\nset -ex\nip link set lo up\nip link set eth0 up\nip addr add 10.0.2.15/24 dev eth0\nmountpoint -q /sys/fs/cgroup || mount -t cgroup2 cgroup2 /sys/fs/cgroup\ntar -xzf /docker.tgz -C /usr/bin --strip-components=1\nrm /docker.tgz\nmodprobe overlay || true\ndockerd --tlsverify --tlscacert=/ca.pem --tlscert=/server.pem --tlskey=/server.key -H tcp://10.0.2.15:2376 -H unix:///var/run/docker.sock --iptables=false --ip6tables=false --bridge=none --ip-forward=false --feature containerd-snapshotter=false --storage-driver=overlay2 &\n',0o100700)
        cpio("ca.pem",authority.public_bytes(pem))
        cpio("server.pem",server.public_bytes(pem))
        cpio("server.key",encode(priv))
        cpio("docker.tgz",Path("docker.tgz").read_bytes())
        cpio("TRAILER!!!",b"",0)
if __name__=="__main__":
    import socket
    with socket.socket() as s:s.bind(("127.0.0.1",23761))
    bundle()
    cmd=["qemu/qemu-system-x86_64.exe","-no-reboot","-display","none","-monitor","none","-serial","file:serial.log","-accel",sys.argv[1] if len(sys.argv)>1 else "whpx","-smp","2","-m","2432",
        "-kernel","boot/vmlinuz-virt","-initrd","preview.initrd","-cdrom","alpine.iso",
        "-append","console=ttyS0 modules=loop,squashfs,sd-mod,usb-storage,virtio_net rootflags=size=1500M panic=1",
        "-nic","user,model=virtio-net-pci,restrict=on,hostfwd=tcp:127.0.0.1:23761-10.0.2.15:2376"]
    proc=subprocess.Popen(cmd,creationflags=subprocess.CREATE_NO_WINDOW)
    Path('qemu.pid').write_text(str(proc.pid))
    print(proc.pid,flush=True)
    # The guest has no persistent disk. The caller verifies TLS and loads the pinned image.
