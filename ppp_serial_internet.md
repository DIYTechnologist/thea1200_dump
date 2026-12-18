# THEA1200 Internet Connectivity via PPP and Fedora

## 1. Overview

This guide enables internet connectivity on THEA1200 using the stock firmware, AmigaOS, MiamiDX and a Fedora Linux gateway.

No modifications to the THEA1200 kernel, NAND or bootloader are required.

Connection architecture:

    AmigaOS / MiamiDX
            |
    Amiberry serial.device
            |
    FTDI USB-to-TTL adapter
            |
    3.3V UART (115200 baud)
            |
    USB-to-TTL adapter
            |
    Fedora PPP server / NAT
            |
    Internet

## 2. Hardware Requirements

- THEA1200 running Workbench.
- Fedora Linux computer with internet connectivity.
- FTDI USB-to-TTL adapter for THEA1200.
- USB-to-TTL adapter for Fedora.
- Three jumper wires.
- Both adapters must use compatible 3.3V logic levels.

Alternatively, use an FTDI USB NMC-2.5M USB-to-USB null-modem cable.

### Wiring

| THEA1200 FTDI adapter | Fedora USB-TTL adapter |
|---|---|
| TX | RX |
| RX | TX |
| GND | GND |

Do not connect VCC between the adapters.

Connect each adapter to its respective computer's USB port. Do not connect either adapter to the THEA1200 motherboard debug UART.

## 3. Required Amiga Software

Download the following packages:

| Package | Download |
|---|---|
| MUI 3.8 | https://ftp.fau.de/aminet/util/libs/mui38usr.lha |
| MiamiDX 1.0c Main | https://ftp.fau.de/aminet/comm/tcp/MiamiDx10cmain.lha |
| MiamiDX 1.0c MUI | https://ftp.fau.de/aminet/comm/tcp/MiamiDx10c-MUI.lha |
| LhA, if not already installed | https://aminet.net/package/util/arc/lha |

Transfer the archives to THEA1200 using a FAT32 USB stick.

## 4. Configure Amiberry

Shut down THEA1200 and connect the Workbench USB stick to Fedora.

Back up the existing `thea1200_system.uae` configuration file.

Add or amend the following settings:

```ini
serial_port=/dev/ttyUSB0
serial_hardware_ctsrts=false
serial_translate=false
serial_on_demand=false
bsdsocket_emu=false
```

Do not replace the entire UAE configuration file.

The serial device path must correspond to the FTDI adapter on THEA1200.

Amiberry's emulated bsdsocket.library must remain disabled because MiamiDX provides the native Amiga TCP/IP stack.

Reconnect the Workbench USB stick and FTDI adapter, then start THEA1200.

## 5. Install MUI 3.8

Copy `mui38usr.lha` into the Amiga RAM Disk.

Open the Amiga Shell:

```amigados
Lha x RAM:mui38usr.lha RAM:
```

Open the extracted MUI drawer in Workbench.

Run the MUI installer and follow the installation instructions.

Reboot Workbench after installation.

Verify:

```amigados
Version muimaster.library
```

## 6. Install MiamiDX

Copy both MiamiDX archives into the RAM Disk.

Extract both archives into the same location:

```amigados
Lha x RAM:MiamiDx10cmain.lha RAM:
Lha x RAM:MiamiDx10c-MUI.lha RAM:
```

Open the resulting `MiamiDx10_Install` drawer.

Run the installer and select an installation destination, for example:

```text
Work:MiamiDX
```

Launch MiamiDX after installation.

## 7. Configure MiamiDX Hardware

Navigate to:

    Hardware -> New -> Serial

Configure the serial hardware:

| Setting | Value |
|---|---|
| Name | Fedora |
| Device | serial.device |
| Unit | 0 |
| Baud rate | 115200 |
| Data bits | 8 |
| Stop bits | 1 |
| Parity | None |
| Flow control | XON/XOFF |
| Modem type | Nullmodem |

XON/XOFF is required for the tested three-wire configuration.

Do not select RTS/CTS.

Under modem settings, select the Nullmodem profile.

Do not configure telephone modem initialisation commands.

## 8. Configure MiamiDX Dialer

Navigate to the Dialer tab.

Create a dialer entry:

| Setting | Value |
|---|---|
| Name | nodial |
| Telephone number | None |
| Login script | None |
| Modem dialing | None |

## 9. Configure MiamiDX PPP Interface

Navigate to:

    Interfaces -> New

Select:

    PPP-dial out
    Internet

Configure:

| Setting | Value |
|---|---|
| Interface name | ppp0 |
| Hardware | Fedora |
| Dialer | nodial |
| Authentication | None |
| Local IP address | Dynamic / PPP negotiation |
| Remote IP address | Dynamic / PPP negotiation |
| MTU | 1500 |
| Default route | Enabled |

Fedora will assign the addresses during PPP negotiation:

| Device | IP address |
|---|---|
| Fedora PPP interface | 10.77.0.1 |
| THEA1200 | 10.77.0.2 |

The equivalent static configuration is:

    Local IP: 10.77.0.2
    Remote IP: 10.77.0.1
    Gateway: 10.77.0.1

Disable VJ compression if the option is available. Fedora rejects compression during negotiation if MiamiDX requests it.

## 10. Configure DNS

In MiamiDX, navigate to:

    Database -> DNS Servers

Add:

```text
1.1.1.1
1.0.0.1
```

Save the MiamiDX configuration as the default configuration.

## 11. Install Fedora PPP Server

Install the required package:

```bash
sudo dnf install ppp
```

Identify the USB serial adapter:

```bash
lsusb
ls -l /dev/ttyUSB*
ls -l /dev/serial/by-id/
```

This guide assumes `/dev/ttyUSB0`.

Substitute the correct device if required.

Ensure picocom, minicom or any other serial terminal is closed before starting PPP.

## 12. Start Fedora PPP Server

Run:

```bash
sudo pppd /dev/ttyUSB0 115200 \
  10.77.0.1:10.77.0.2 \
  local noauth xonxoff \
  passive nodetach debug \
  nodefaultroute noipv6 novj noccp
```

Leave this terminal running.

In MiamiDX, navigate to the General tab and select Online.

Successful PPP negotiation produces output similar to:

```text
Using interface ppp0
Connect: ppp0 <--> /dev/ttyUSB0
sent [LCP ConfReq ...]
rcvd [LCP ConfReq ...]
sent [LCP ConfAck ...]
rcvd [LCP ConfAck ...]
sent [IPCP ConfReq ...]
local  IP address 10.77.0.1
remote IP address 10.77.0.2
```

Verify the connection from another Fedora terminal:

```bash
ip addr show ppp0
ping -c 5 10.77.0.2
```

The PPP interface should have the following addresses:

```text
inet 10.77.0.1 peer 10.77.0.2/32
```

## 13. Configure Fedora Internet Sharing

Identify the active internet interface:

```bash
ip route get 1.1.1.1
```

Identify its firewall zone:

```bash
sudo firewall-cmd --get-active-zones
```

The tested configuration uses:

| Setting | Value |
|---|---|
| Internet interface | wlp0s20f3 |
| Internet firewall zone | FedoraWorkstation |
| PPP interface | ppp0 |
| PPP firewall zone | amigappp |
| Firewall policy | amigaInternet |

Substitute the appropriate internet firewall zone if your configuration differs.

Create a dedicated firewall zone and forwarding policy:

```bash
sudo firewall-cmd --permanent --new-zone=amigappp

sudo firewall-cmd --permanent --new-policy=amigaInternet

sudo firewall-cmd --permanent --policy=amigaInternet \
  --add-ingress-zone=amigappp

sudo firewall-cmd --permanent --policy=amigaInternet \
  --add-egress-zone=FedoraWorkstation

sudo firewall-cmd --permanent --policy=amigaInternet \
  --set-target=ACCEPT

sudo firewall-cmd --permanent --policy=amigaInternet \
  --add-masquerade
```

Validate and reload the firewall:

```bash
sudo firewall-cmd --check-config
sudo firewall-cmd --reload
```

Note: Reloading firewalld discards existing runtime-only firewall changes.

Assign the PPP interface to the dedicated firewall zone:

```bash
sudo firewall-cmd --zone=amigappp \
  --change-interface=ppp0
```

Verify IP forwarding:

```bash
sysctl net.ipv4.ip_forward
```

Expected output:

```text
net.ipv4.ip_forward = 1
```

If forwarding is not enabled:

```bash
sudo sysctl -w net.ipv4.ip_forward=1
```

Verify firewall configuration:

```bash
sudo firewall-cmd --get-active-zones
sudo firewall-cmd --get-active-policies
sudo firewall-cmd --info-policy=amigaInternet
```

The policy permits Amiga-originated traffic to networks accessible through the FedoraWorkstation firewall zone, including the local LAN and internet.

## 14. Test Internet Connectivity

From the Amiga Shell:

```amigados
MiamiPing 10.77.0.1
MiamiPing 1.1.1.1
MiamiPing aminet.net
```

If MiamiPing is not available in the shell path, execute it from the MiamiDX installation drawer.

| Test | Purpose |
|---|---|
| 10.77.0.1 | Local PPP gateway connectivity |
| 1.1.1.1 | Internet connectivity and NAT |
| aminet.net | DNS resolution |

On Fedora, monitor traffic using:

```bash
sudo tcpdump -ni ppp0
```

## 15. Subsequent Connections

The firewall zone and policy are persistent and only need creating once.

Start the PPP server:

```bash
sudo pppd /dev/ttyUSB0 115200 \
  10.77.0.1:10.77.0.2 \
  local noauth xonxoff \
  passive nodetach debug \
  nodefaultroute noipv6 novj noccp
```

Connect using MiamiDX.

After the PPP interface appears, reapply its runtime firewall zone assignment:

```bash
sudo firewall-cmd --zone=amigappp \
  --change-interface=ppp0
```

If Fedora assigns a different PPP interface number, substitute the correct interface.

## 16. Troubleshooting

### PPP repeatedly sends LCP ConfReq

Example:

```text
sent [LCP ConfReq ...]
LCP: timeout sending Config-Requests
```

Check:

- MiamiDX flow control is set to XON/XOFF.
- Fedora pppd uses the xonxoff option.
- Both endpoints use 115200 baud.
- MiamiDX modem type is Nullmodem.
- TX and RX are crossed.
- GND is connected.
- No other application has opened the serial port.

A flow-control mismatch caused this issue during the original testing.

### PPP connects but internet access fails

Check:

```bash
ip addr show ppp0
sysctl net.ipv4.ip_forward
sudo firewall-cmd --get-active-zones
sudo firewall-cmd --get-active-policies
```

Ensure ppp0 belongs to the amigappp firewall zone and that the forwarding policy is active.

### IP connectivity works but hostnames fail

Verify DNS entries in MiamiDX:

```text
1.1.1.1
1.0.0.1
```

### PPP rejects DNS or compression

IPCP rejection of DNS negotiation or VJ compression is expected with the documented pppd configuration.

DNS is configured manually in MiamiDX and compression is disabled on Fedora.

These rejections do not prevent a successful PPP connection.

## 17. Remove Fedora Internet Sharing

To remove the dedicated firewall configuration:

```bash
sudo firewall-cmd --zone=amigappp \
  --remove-interface=ppp0

sudo firewall-cmd --permanent \
  --delete-policy=amigaInternet

sudo firewall-cmd --permanent \
  --delete-zone=amigappp

sudo firewall-cmd --reload
```

Restore IPv4 forwarding to its original setting if it was changed and is not required by other services.

## 18. Verified Results

Tested on THEA1200 with stock firmware and Workbench 3.2.

| Feature | Result |
|---|---|
| FTDI USB serial support | Working |
| Amiberry serial passthrough | Working |
| Bidirectional serial | Working |
| Baud rate | 115200 |
| Flow control | XON/XOFF |
| PPP negotiation | Successful |
| IPv4 connectivity | Working |
| Fedora NAT | Working |
| Internet connectivity | Working |
| Firmware modifications | None |
| Kernel modifications | None |
| NAND modifications | None |

Measured local PPP performance:

```text
4 packets transmitted
4 packets received
0% packet loss
Minimum latency: 37.216 ms
Average latency: 39.200 ms
Maximum latency: 41.429 ms
```

Theoretical serial throughput at 115200 baud using 8N1 framing:

    115200 / 10 = 11520 bytes/second
    Maximum: 11.52 KB/s per direction before PPP overhead

Sustained file-transfer throughput has not yet been measured.

## 19. References

- MiamiDX PPP configuration:
  https://www.geocities.ws/allforamiga/mister_miamidx.html
- PPP daemon documentation:
  https://ppp.samba.org/pppd.html
- Firewalld policies:
  https://firewalld.org/documentation/man-pages/firewalld.policies.html
- Firewalld commands:
  https://firewalld.org/documentation/man-pages/firewall-cmd
- Aminet:
  https://aminet.net/
