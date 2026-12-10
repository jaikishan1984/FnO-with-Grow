# Run the desk on a free cloud server

**Recommended now: Oracle Cloud Always Free in Mumbai → [ORACLE.md](ORACLE.md)** (Indian server, permanent IP that
doubles as the static IP Groww needs for live orders). The Google Cloud steps below still work.

The desk needs a computer that is always on (the 2-second premium pulse, candle checks and paper trades run all day),
so it can't run on Vercel-style "serverless" hosting. This guide uses **Google Cloud's Always Free e2-micro VM**:
always on, 30 GB disk, free every month (Google asks for a card to verify you; the e2-micro in the regions below
stays free).

Nothing changes on the Mac: without `DESK_PASSWORD` the desk runs exactly as before.

## What's different on the server
- **Desk password:** every page needs it (set once during setup; you stay logged in 30 days per device).
- **HTTPS:** a free certificate via Caddy, on an address like `https://34-56-78-90.sslip.io`.
- **Groww login (once a day, Groww's login lasts ~16 h):** tap **Connect Groww** → **Open Groww login** → log in on
  groww.in → you land on a `localhost…` page that **doesn't load** (expected: Groww only allows that address) →
  copy the **whole address** from the address bar → paste it into the desk → **Finish login**.
  On iPhone: tap the address bar, select all, copy.
- Your journal, reports, pulse samples, Groww token and desk password live on the server's disk in `/opt/desk-data`,
  never in GitHub.

## One-time setup (about 15 minutes)
1. Create a Google Cloud account at https://cloud.google.com/free (you do this: it needs your card for verification).
2. Console → **Compute Engine → VM instances → Create instance**:
   - Region: **us-central1**, **us-east1** or **us-west1** (only these are in the free tier)
   - Machine type: **e2-micro**
   - Boot disk: **Debian**, **Standard persistent disk**, **30 GB**
   - Firewall: tick **Allow HTTP traffic** and **Allow HTTPS traffic**
   - Create.
3. Click **SSH** next to the VM. In the window that opens, paste:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/jaikishan1984/FnO-with-Grow/main/deploy/setup.sh -o setup.sh && bash setup.sh
   ```
   Choose the desk password when asked. At the end it prints your desk address.
4. Open that address on your phone or laptop, enter the password, then **Connect Groww**.

## Update to the latest code
SSH into the VM and run the same command again. Data, password and Groww login are kept.

## Useful commands (on the VM)
- Desk log: `sudo docker logs --tail 50 desk`
- Restart: `sudo docker restart desk`
- Change the password: `sudo rm /opt/desk-data/env` and run the setup command again.

## Notes
- The server is in the US; Groww is reached over the internet (a few hundred ms), fine for 2-second polling.
  The setup checks that Groww is reachable; if Groww ever refuses non-Indian servers, the same script works on an
  Oracle Cloud Always Free VM in Mumbai.
- Free allowance includes 1 GB of outgoing data a month; responses are compressed (~12 KB per refresh), so a
  dashboard open all trading day uses roughly 150–200 MB.
- If the Mac desk also runs, the two keep separate paper journals. Use one.
