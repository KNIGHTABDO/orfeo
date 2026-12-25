# Orfeo ARM renderer

The factory owns the queue. The systemd timer runs one disposable, low-priority
Docker worker when a task is queued and no worker has a live lease. A desktop
completion gives the PC two minutes to pick up its next task. The desktop
worker prefix is `astra-`. Set `desktopLastJob` in the factory's config.json
to the last eligible job ID and restart the artwork service to change the cutoff.
The current batch ends at job 311. A PC that remains open can still poll.

On the Oracle host with Docker, systemd and the existing Orfeo stack, run from
server/orfeo-artwork using a clean build context without local caches.

```sh
sudo docker build -t orfeo-render:arm -f Worker.Dockerfile .
sudo install -d /opt/orfeo-render
sudo install -m644 deploy/oracle.py deploy/oracle.mjs native/chrome.mjs /opt/orfeo-render/
sudo install -m644 deploy/orfeo-render.service deploy/orfeo-render.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo python3 /opt/orfeo-render/oracle.py --check
sudo systemctl enable --now orfeo-render.timer
```

The check tests authenticated connectivity without taking a job. The timer
uses the existing render-only token through stdin. Chromium runs sandboxed
with offline pages. Its namespace syscall profile is derived from the running
factory container on this host. If the Docker runtime layout changes, check
the path to the OCI spec in oracle.py.

Use `journalctl -u orfeo-render.service` for results. To pause future cloud
jobs while allowing the current render to finish, stop the timer. The local
worker and music service are independent.
