"""Opt-in local appliance. Changes only the calling process's Docker environment."""
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
VM = ROOT / "work" / "docker7210"


def connect():
    if not (VM / "image.id").is_file():
        return False
    image = (VM / "image.id").read_text().strip()
    if not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise ValueError("invalid preview image")
    env = dict(os.environ)
    env.pop("DOCKER_CONTEXT", None)
    env.update(PATH=str(VM/"docker")+os.pathsep+env["PATH"], DOCKER_HOST="tcp://127.0.0.1:23761",
               DOCKER_TLS_VERIFY="1", DOCKER_CERT_PATH=str(VM/"tls"), DOCKER_CONFIG=str(VM/"client"),
               B06_DOCKER_IMAGE=image, B04_TEST_DOCKER_IMAGE=image)
    def docker(*args, timeout=6):
        return subprocess.run([str(VM/"docker"/"docker.exe"), *args], env=env, timeout=timeout,
                              capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    with socket.socket() as s:
        s.settimeout(1)
        boot = s.connect_ex(("127.0.0.1", 23761)) != 0
    if boot:
        subprocess.run([sys.executable, str(ROOT/"preview_vm.py")], check=True, timeout=30)
    until = time.monotonic()+45
    while True:
        try:
            result = docker("version", "--format", "{{.Server.Os}} {{.Server.Version}}")
        except subprocess.TimeoutExpired:
            if boot and time.monotonic() < until:
                continue
            raise
        if result.returncode == 0 and result.stdout.startswith("linux "):
            break
        if time.monotonic()>until or not boot:
            raise RuntimeError("Docker TLS connection failed. Check work/docker7210/serial.log")
        time.sleep(1)
    if docker("image","inspect",image).returncode:
        docker("load","-i",str(VM/"python.tar"),timeout=90).check_returncode()
    if docker("image","inspect","--format","{{.Id}}",image).stdout.strip()!=image:
        raise RuntimeError("Pinned local image not loaded")
    os.environ.pop("DOCKER_CONTEXT", None)
    os.environ.update({k:env[k] for k in ("PATH","DOCKER_HOST","DOCKER_TLS_VERIFY","DOCKER_CERT_PATH",
                                          "DOCKER_CONFIG","B06_DOCKER_IMAGE","B04_TEST_DOCKER_IMAGE")})
    os.environ["PREVIEW_DOCKER_VERSION"]=result.stdout.strip()
    return True


if __name__=="__main__":
    if not connect():
        raise SystemExit("Missing 7210 appliance")
    print("Docker",os.environ["PREVIEW_DOCKER_VERSION"],os.environ["B06_DOCKER_IMAGE"])
    if len(sys.argv)>1:
        sys.exit(subprocess.call(sys.argv[1:]))
