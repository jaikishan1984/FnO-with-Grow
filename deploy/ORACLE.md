# Run the desk on Oracle Cloud Always Free (Mumbai)

A free Linux server in Mumbai that runs the desk all day, even when your Mac is off. Its **reserved public IP never
changes**, so later it is also the static IP you register with Groww for live orders (SEBI rule for API orders).

What you do yourself: create the Oracle account (it needs your card for verification), click through the console,
and type the desk password. Never share your Oracle password with anyone.

## 1. Create the account (10 min)
1. Go to https://www.oracle.com/cloud/free/ → **Start for free**.
2. **Home Region: India West (Mumbai)**. This can't be changed later, and free servers only run in the home region.
3. Finish the card verification (Oracle places a small temporary hold; Always Free resources cost nothing).
4. Recommended: **upgrade to Pay As You Go** (Billing & Cost Management → Upgrade and Manage Payment). It stays ₹0
   as long as you only use Always Free resources, and Oracle does **not reclaim idle servers** on paid accounts
   (on free-only accounts a server that looks idle for 7 days can be stopped; the desk is quiet outside market hours).
   Then add a **budget alert** (Billing → Budgets → e.g. ₹100) so you'd hear about any charge.

## 2. Create the server (5 min)
Console → **Compute → Instances → Create instance**:
- **Name:** `desk`
- **Image:** Change image → **Canonical Ubuntu 24.04** (22.04 also fine)
- **Shape:** Change shape → **Ampere → VM.Standard.A1.Flex**, **1 OCPU, 6 GB memory** (Always Free eligible).
  If it says *Out of capacity*, try another availability domain, try again later, or pick
  **Specialty and previous generation → VM.Standard.E2.1.Micro** (also free; smaller, still enough).
- **Networking:** create a new virtual cloud network + **public subnet**, **Assign a public IPv4 address: Yes**
- **SSH keys:** **Generate a key pair for me** → **Save private key** (keep this file safe: it is the key to the server)
- **Create**. Wait until it shows **Running**.

## 3. Make the IP permanent (the "static IP")
Instance page → **Attached VNICs** → click the VNIC → **IPv4 Addresses** → ⋮ on the row → **Edit** →
**Reserved public IP** → **Create a new reserved IP** (name `desk-ip`) → **Update**.
Write down this IP: it stays the same even if the server is stopped or rebuilt.

## 4. Open the web ports in Oracle's cloud firewall
Instance page → click the **Subnet** → **Security Lists** → **Default Security List** → **Add Ingress Rules**:
- Source CIDR `0.0.0.0/0`, IP protocol **TCP**, Destination port **80** → Add
- Same again with destination port **443**

(The setup script opens the same ports in the server's own firewall, which Oracle's Ubuntu image also blocks.)

## 5. Install the desk (10 min)
On your Mac, in Terminal (replace the key file name and IP):
```bash
chmod 600 ~/Downloads/ssh-key-XXXX.key
```
```bash
ssh -i ~/Downloads/ssh-key-XXXX.key ubuntu@YOUR.RESERVED.IP
```
Answer `yes` the first time. Then, on the server:
```bash
curl -fsSL https://raw.githubusercontent.com/jaikishan1984/FnO-with-Grow/main/deploy/setup.sh -o setup.sh && bash setup.sh
```
Choose the **desk password** when asked (at least 10 characters). At the end it prints:
- the desk address, like `https://152-67-1-2.sslip.io`
- the server's public IP (the one to register with Groww later)

## 6. Every morning
Open the desk address on your phone or laptop → password (remembered 30 days per device) → **Connect Groww** →
log in on groww.in → you land on a `localhost…` page that doesn't load (expected) → copy the **whole address** →
paste it into the desk → **Finish login**. Then the desk runs on its own all day.

Stop the Mac desk once the server one runs: the two would keep separate paper journals.

## Update to the latest code
SSH in (step 5) and run the same `curl … setup.sh` command again. Data, password and Groww login are kept.

## Useful commands (on the server)
- Desk log: `sudo docker logs --tail 50 desk`
- Restart: `sudo docker restart desk`
- Change the desk password: `sudo rm /opt/desk-data/env`, then run the setup command again.

## Later: live orders
Buy the Groww Trade API, then on Groww's API Keys page register **this server's reserved IP**. The live auto-trading
part of the desk (real orders, exchange-side stop, fill checks, daily ₹ loss cap) is built and tested on paper first.
