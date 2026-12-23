# Lynx-Enigma2

Lynx for Enigma2 satellite receivers: watch UK amateur TV repeaters on a shop-bought box, with every repeater listed and ready to tune, and their BATC streams too.

Part of the Lynx family, with the [Lynx DATV Receiver](https://github.com/G8YTZ/lynx-datv-receiver) and [Lynx-Tx](https://github.com/G8YTZ/Lynx-DATV-Tx).

**Status: Working, in testing.** Proven on a Zgemma H11S with OpenATV 8.0.1: 23 cm DVB-S2 straight into the box's satellite tuner from 1000 kS/s up, 4K HEVC on air, BATC streams, channel hopping between the two.

**Tested on:**
- **Zgemma H11S,** OpenATV 8.0.1: Everything, on air and streams (several boxes, October 2026).

**Reported working by the community:**
- **Zgemma H9S SE:** "Works just like the H11S" (October 2026).
- **Octagon SF8008 4K Combo:** Works (October 2026).

Thank you to everyone who has tried Lynx and said how it went.

Tried it on another box? Please say how it went on the issues page.

## The idea

A satellite receiver's tuner covers 950 to 2150 MHz, so 23 cm repeaters go straight in, and the box already decodes HEVC to HDMI. What it lacks is knowing where the repeaters are. Lynx adds:

- **Every UK repeater, ready to tune:** From the RSGB ETCC list (frequencies, locations, status) and the BATC wiki (symbol rates), sorted by distance from you.
- **Pick and watch:** Choose a repeater and the box finds its programme by itself; no channel numbers, and it still works if a repeater changes its service name or IDs.
- **BATC streams:** Repeaters streaming on the BATC streamer are marked LIVE and play over the internet, so you can see a repeater beyond radio range, or check it is on before pointing an antenna.
- **Lynx on screen:** The broadcast name, callsign, town, distance, frequency, symbol rate, picture size and LNB supply, with the real modulation and FEC, signal level, MER and margin read from the demodulator, and a **magic eye** for pointing antennas.
- **Other bands** (3.4 and 10 GHz) through a suitable LNB, each with its own local oscillator.

LNB power is on by default, to feed the small inline preamplifiers that run from it, and can be switched off in Settings.

## 1. Setting up the box

Tested on the Zgemma H11S and H9S SE and the Octagon SF8008. Other Enigma2 boxes with a DVB-S2 tuner should work the same way. Lynx needs **OpenATV 8 or later** (7.x is end of life; the older images a box may come with miss the picture on many BATC streams). Already on OpenATV 8? Go straight to step 3.

### Step 1: First power-up (the image the box came with)

Plug in the network cable first. The box runs its own set-up wizard; you only need it to reach the network, as this image is about to be replaced:
- **Language:** English (GB).
- **Network:** Enabled **Yes**.
- **Everything else:** Accept what it offers, and skip the tuner set-up and the channel scan.

Then note the box's address: **Menu, Setup, System, Network** (such as 192.168.0.80). **Do not run a software update on this image**: on an old image it can fail part-way and leave the box worse off.

### Step 2: Put OpenATV 8 on it

On a multiboot box such as the H11S, OpenATV 8 goes in a spare slot, so the image the box came with stays as it was: your way back.

**With a USB stick in the box:** **Menu, Setup, Software Management, Flash online**, the newest OpenATV 8 build for your box, then a free slot. Without a stick or disc it says "could not find suitable media"; then use a computer, as follows. The commands are the same on a Mac and on Windows.

   **a. Open a command window.**
   - **Mac:** Open **Terminal** (Applications, Utilities).
   - **Windows 10 or 11:** Open **PowerShell** (type PowerShell in the Start menu).

   **b. Find two more things:**
   - **A free slot:** On the box, **Menu, Standby / Restart, Multiboot Image Selector** lists what is in each slot. Pick an empty one (2, 3 or 4). Never the slot with the image the box came with: that is your way back.
   - **The image's address:** In a browser, open [images.mynonpublic.com/openatv](https://images.mynonpublic.com/openatv/), choose your box (zgemmah11s for the H11S), then the newest **8.x** `_multi.zip`, and copy its link. On 26 October 2026 that was `https://images.mynonpublic.com/openatv/8.0/zgemmah11s/openatv-8.0.1-zgemmah11s-20261026_multi.zip`.

     Or, on a Mac, let Terminal find the newest one for you (for another box, put its name in place of zgemmah11s):
     ```
     curl -sL https://images.mynonpublic.com/openatv/json/zgemmah11s | tr ',' '\n' | grep -o 'https[^"]*openatv-8[^"]*_multi.zip' | sed 's#\\##g' | sort | tail -1
     ```

   **c. Let the box download the image.** Type this as one line, with your box's address and the image's address in place of the examples (the box fetches the image itself; nothing is saved on your computer):
   ```
   ssh root@192.168.0.80 "mkdir -p /home/root/flash && cd /home/root/flash && wget -O image.zip https://images.mynonpublic.com/openatv/8.0/zgemmah11s/openatv-8.0.1-zgemmah11s-20261026_multi.zip && unzip -o image.zip && ls h11"
   ```
   The first time, answer `yes` to trusting the box. After a minute or two it should end with `rootfs.tar.bz2` and `uImage`. If it doesn't, stop here and check the addresses.

   **d. Flash it,** with your box's address and the free slot after `-m` (here slot 2):
   ```
   ssh root@192.168.0.80 "nohup /usr/bin/ofgwrite -r -k -m2 /home/root/flash/h11 > /home/root/flash/ofgwrite.log 2>&1 &"
   ```
   The box's screen shows the progress. When it says it has flashed, choose that slot in the **Multiboot Image Selector** (Menu, Standby / Restart); the old image may list it oddly (such as "Type root to log in with supervisor privileges"), which is fine. The box restarts with the OpenATV 8 logo.

### Step 3: OpenATV 8's set-up wizard

- **Language:** English (GB).
- **Video:** Automatic mode selection **Yes**, then **2160p 50 Hz** on a 4K TV or monitor, or the best mode yours supports. Pick 50 Hz in Europe, not 30 or 60.
- **Network:** Enabled **Yes**; **Wake on LAN** is worth switching on too.
- **Time:** Synchronise the time using **NTP**.
- **Tuner:** Configuration mode **Simple**, **Single**, then a satellite: **any** will do, such as **Astra 28.2°E** if the box also watches UK satellite TV, or **Astra 19.2°E**. Lynx only needs the tuner set up with a universal LNB, which Simple always is.
- **Channel scan:** Skip it; Lynx does not need one.

### Step 4: Check the tuner

**Menu, Setup, Tuner Configuration, Tuner A** should show **Simple**, **Single** and a satellite; set it and save if not. The wizard can leave tuner A "not configured", and Lynx cannot tune anything until it is set (it says so). Nothing else needs changing for 23 cm; Lynx works out the frequencies.

- **Any satellite:** Lynx uses whichever one the tuner is set up for (19.2°E if there are several). It never points anything at it: the entry just gives the 23 cm frequencies somewhere to live.
- **The LNB must be universal (9750 MHz):** Simple mode always is. In **Advanced** mode, set the LNB to **Universal LNB** (or user defined, 9750 MHz low band); anything else, Lynx says so instead of tuning.
- **On a Combo box** (a satellite and a terrestrial tuner, such as the Octagon SF8008 4K Combo), set up the **satellite** tuner.
- **Satellite TV on the same box too:** Simple, **DiSEqC A/B**, with your dish's satellite on one port and another satellite on the other; the 23 cm antenna goes on the port Lynx uses (19.2°E if either is 19.2°E, else the first).

### Step 5: Full HD menus (recommended)

OpenATV's MetrixHD skin draws its menus at 1280x720 out of the box, so the Lynx bar, the magic eye and the PPM look soft on a big screen. Switch it to Full HD:

1. **Menu, Plugins, MyMetrixLite** (MetrixHD's own settings), then **Other settings**.
2. Set **EHD** (Enhanced HD) to **Full HD**. Leave "advanced picon scaling" at No.
3. Press **green**. MetrixHD rebuilds its pictures, which takes a few minutes.

**Give it 30 minutes and do not switch the box off meanwhile**: it is rebuilding every picture in the skin. Our box then sat on "Processing" for over an hour although the job was long done. If it is still there after 30 minutes, restart the GUI (Menu, Standby / Restart, Restart GUI, or over SSH `wget -qO- "http://127.0.0.1/api/powerstate?newstate=3"`). To check it worked: `cat /sys/class/graphics/fb0/virtual_size` on the box should say `1920,2160` (it says `1280,1440` at 720).

## 2. Installing Lynx

Lynx installs from the box itself, over the network. It goes into the image you are running: each slot is a separate system, so Lynx installed in the old image is not in OpenATV 8.

**Log in to the box:**
- **Mac or Linux:** Open Terminal and type `ssh root@<box address>`.
- **Windows 10 or 11:** Open PowerShell and type the same.

OpenATV's root login has no password; answer `yes` if asked whether to trust the box. You are on the box when the prompt changes to something like `root@zgemmah11s:~#`. After a reflash, SSH may refuse with a warning that the box's "host key has changed": clear the old key on your computer with `ssh-keygen -R <box address>` and log in again.

**Then type these on the box, one at a time,** waiting for the prompt to come back after each (pasted together with the login line, they are lost while it connects):
```
opkg update && opkg upgrade
```
```
wget -qO- https://raw.githubusercontent.com/G8YTZ/Lynx-Enigma2/main/tools/install.sh | sh
```
The first brings OpenATV 8 up to date ("No packages installed or removed" means it already was). The second installs the stream players (nothing for you to set up), downloads the latest Lynx, installs it and restarts the box's GUI. It ends with "Lynx: installed; restarting the GUI".

**Open Lynx:** On the remote, **Menu**, then the plugin browser (**Plugins**), then **Lynx: UK ATV Repeaters** (it may be further down the list; scroll to find it). It is also under the blue button's **Extensions** list. Once **Open Lynx at start-up** is on and saved (below), you won't need to find it again.

### Lynx's settings

The first time, Lynx opens its settings by itself; after that they are on **blue** in the Lynx list. **Up and down** pick a line, **left and right** change it, **green** saves, **red** goes back without saving.

| Setting | What it does | Choose |
|---|---|---|
| **Your locator** | Sorts the list by distance from you. Type it with the number keys, or press **TEXT** for an on-screen keyboard; upper or lower case both work. | Yours, such as JO01 or JO01AJ. |
| **LNB supply on the cable** | The DC the box puts up the coax: 13 V, 18 V or off. | **13 V** to power an inline preamp (the cooler choice); **off** for a feed with no preamp, or an antenna that is a DC short. Off also cuts power to a dish on the same tuner, for the satellite Lynx uses. |
| **9 cm LNB oscillator** | For 9 cm repeaters through a C-band LNB. | 5150 unless your LNB says otherwise. |
| **3 cm LNB oscillator** | For 10 GHz repeaters. A standard 9750 MHz LNB puts them below the tuner, so they need a 9 GHz one. | 9000 with a 9 GHz LNB. |
| **Show repeaters listed as off air** | Includes repeaters the RSGB list marks as off air. | **No**, unless you are checking one. |
| **Open Lynx at start-up** | The box goes straight to Lynx whenever it starts, instead of the TV screen. | **Yes** on a box kept for ATV. |
| **BATC live streams** | Checks the BATC streamer every hour: LIVE markers, stream-only repeaters, and the BATC Live channel list. | **Yes**. |
| **Every BATC stream in the list** | Adds every stream on the BATC streamer at the end of the list, members' and event streams too, offline ones greyed. | Your choice; **No** keeps the list to repeaters. |
| **Remote receivers' hub** | The Lynx-Edge hub whose remote receivers go in a section of their own at the end of the list, as address:port. | The one you were given, such as hub.example.org:9900; empty for none. A preset for one of the hub's receivers fills it in by itself. |
| **Player for streams** | Which player plays BATC streams. | **Automatic** (gstplayer, then exteplayer3 on yellow). |
| **Lynx updates at start-up** | At each start, looks for a newer Lynx. | **Ask before installing**, or **Install by itself** on a box nobody watches. |
| **PPM audio meter on the Lynx bar (RF only)** | A BBC-style stereo peak programme meter at the left of the Lynx bar while watching on air: red needle left, green right; PPM 4 is -18 dBFS. It disappears on BATC streams, whose sound Lynx cannot reach. | **Yes**, unless you want the bar's text further left. |
| **BATC chat on the picture** | New messages from the BATC chat of the repeater or stream you are watching, shown as bubbles at the top right of the picture for about 10 s each (read only: nothing is sent, so no login). Not while the Lynx list is open. | **Yes**. |
| **Dolby (AC3) sound** | Repeaters sending 5.1 sound use Dolby (AC3). **Stereo** has the box decode it to two channels: it works on every TV and monitor, and Lynx sets it once when first installed. **Passed on** sends it as it is, for an AV receiver to decode into true 5.1; a TV or monitor that cannot decode Dolby is then silent. **Automatic** (only on boxes that let Lynx read what the screen accepts over HDMI; not the Zgemma H11S) chooses for you. This is the box's own audio setting (Setup, Audio, AC3 downmix), so the two always agree. | **Stereo**, unless the box feeds an AV receiver. |

**Entering your locator:**
1. With **Your locator** highlighted, press **TEXT** for the on-screen keyboard (easiest), or type straight in with the number keys as on an old phone: press a key repeatedly to step through its letters (**5** for J, **6** three times for O).
2. Type four or six characters, such as **JO01** or **JO01AJ**. Six gives a more exact distance. Upper or lower case both work, and Lynx ignores any stray spaces or symbols the number keys slip in.
3. On the keyboard, finish with its **OK** or **green** to put the text in.
4. Don't know yours? Look up your address on a locator map such as [QRZ's grid mapper](https://www.qrz.com/gridmapper), or ask a local amateur.

Then press **green** to save. The list is sorted from your locator, and Lynx is ready to watch.

**Before you watch on air, check the tuner once more.** Lynx's settings do not include it: it is the box's own setting. **Menu, Setup, Tuner Configuration, Tuner A**: **Simple**, **Single** and a satellite, then save (see [step 4](#step-4-check-the-tuner)). If it is not set, Lynx says "No tuner set up" instead of tuning.

**From a PC instead** (for working on Lynx itself): clone this repository, or download it with GitHub's **Code, Download ZIP**, and from its folder run `tools/deploy.sh <box address>`. That copies your copy of Lynx to the box and restarts the GUI.

## 3. Updating

**Everything:** Run the same two lines on the box again:
```
opkg update && opkg upgrade
wget -qO- https://raw.githubusercontent.com/G8YTZ/Lynx-Enigma2/main/tools/install.sh | sh
```
The first updates the box's own software (OpenATV, ServiceApp and the players); the second updates Lynx.

Your settings stay as they are: they live in the box's own settings file, not with Lynx. The repeater list comes with Lynx, so updating Lynx updates the list too. The BATC stream list updates itself every hour.

**From the remote instead:** **Menu, Setup, Software Management, Software update** does what the first line does. Lynx is not part of the feed, so a software update leaves it alone; if Lynx ever goes missing after one, run the second line again.

**By itself:** Each time the box starts, Lynx checks GitHub for a newer version and asks whether to install it (Settings, **Lynx updates at start-up**: ask, install by itself, or do not check). **MENU, Check for a newer Lynx now** does the same at any time. This works on installs made with the line above; a copy put on from a PC with `deploy.sh` is left alone.

**Removing Lynx,** on the box:
```
rm -rf /usr/lib/enigma2/python/Plugins/Extensions/LynxRepeaters; /sbin/init 4; sleep 2; /sbin/init 3
```

## 4. Using Lynx

**The list:**
- **OK or green:** Watch the highlighted repeater on air. Lynx scans its one transponder and plays the programme it finds.
- **Yellow:** Watch it over the internet instead. Where the repeater has a live **SRT** stream (marked **SRT** in the list; GB3JT and GB3OO, from their Lynx-Edge), yellow plays that: the picture exactly as transmitted, in H.265. **Left/right** on the Lynx bar steps to the repeater's second programme (the stills carousel), as on air, and **OK** and **EPG** show the repeater's guide, which Lynx reads from the stream itself (the full guide takes up to half a minute to arrive). Otherwise it plays the BATC stream (repeaters marked **LIVE**). **MENU** offers the BATC stream as well when both are live, for its chat page.
- **Blue:** Settings (see [Lynx's settings](#lynxs-settings)).
- **0:** Update the LIVE markers now: asks BATC which streams are live, instead of waiting for the hourly check.
- **MENU:** Every choice in one place, including watching on air while trying every symbol rate (for a listed rate that is wrong), updating the stream status, and **Leave Lynx**.
- **BATC chat: hide or report:** **MENU, BATC chat: hide or report** lists the last messages heard. **OK** on one hides everything from that sender on this box, here as well as on the picture; the sender stays as one line, and OK on it shows them again. The list is kept through updates. Report a message before hiding its sender, as BATC's form asks what was said. To report a message to BATC, scan the QR code with a phone, or go to batc.org.uk/incident-report-form, and choose **Streamer chat**. Posting in BATC chat is for BATC members only, under BATC's [Online Safety Act policies](https://batc.org.uk/club-info/uk-on-line-safety-act/); Lynx only reads it.
- **Tuning by hand:** **MENU, Tune by hand**: type the frequency in MHz (1249, say) with the number keys and choose the symbol rate (1, 1.5, 2, 3 or 4 MS/s, or **Not sure: try them all**). **OK** or **green** watches it. To keep it, give it a name and press **yellow**: it goes at the top of the list as a preset, and **MENU** on a preset changes or deletes it. Presets are kept on the box and survive Lynx updates.
- **EXIT or red** (**Stop** or **Close menu**): Stops a tune in progress, or takes you back to the picture. Left alone for 10 seconds while something is playing, the list goes back to the picture by itself.
- **Stream only:** Repeaters on the BATC streamer but not on the UK list (DB0OZ Bremen, say) are at the end; OK or yellow watches them.
- **SRT stream:** A repeater hidden from the list (off air, say) whose SRT stream is live is at the end too, marked **SRT stream**; OK or yellow watches it. Lynx checks the SRT streams when the list opens and every 30 minutes; **MENU, Check the SRT streams now** does it at once.
- **Remote receivers:** Receivers at members' sites that send what they pick up off air to a Lynx-Edge hub, in a section of their own at the very end, nearest first: callsign, town, distance, the frequency each is tuned to and its locator. **SRT** and white means live: OK or yellow watches it. Grey means no signal just now: OK checks again. They are checked with the SRT streams (when the list opens, every 30 minutes, and with **0**), by asking the hub, so checking pulls no pictures. New receivers appear by themselves. The section shows once the hub's address is set in [Settings](#lynxs-settings), and needs a hub recent enough to give its list.
- **A member's stream:** **MENU, Add a stream**: type the end of its address on the BATC streamer (for batc.org.uk/live/g4fre, that is g4fre). It goes at the top of the list as a preset, marked LIVE while it is streaming; OK watches it.
- **Any other stream:** **MENU, Add a stream** also takes a whole address starting `rtmp://`, `rtmps://` or `srt://`, such as `srt://watch.lynx-datv.uk:8890?streamid=read:gb3oo`. It goes at the top of the list as a preset; OK watches it. An SRT stream from a Lynx-Edge hub brings its programme guide and LynxFax with it.

**The Lynx bar,** while watching:
- **The PPM:** At the left end of the bar, a BBC-style stereo peak programme meter, as on Lynx Rx: red needle for the left channel, green for the right, PPM 4 at -18 dBFS. On air only: it disappears on BATC streams.
- **The magic eye:** Its dark wedge narrows as the signal gets stronger and the margin grows, and closes on a strong, clean signal. Wide open means you are near the edge; dark means no lock.
- **Margin:** Beside the MER, how many dB the signal is above what its modulation and FEC need to decode. Around +3 is a working signal, +10 or more plenty in hand, below +1 at the edge of breaking up.
- **Level:** In dBm on the line below. Uncalibrated, so good for comparing antenna positions; below about -77 dBm the tuner cannot tell any lower, and the margin is the better guide.
- **CH+ and CH-** (or up and down): The next or previous repeater in the list, by the same route (on air or stream). Keep pressing to scroll; each press moves straight on.
- **OK:** Hides or shows the bar.
- **The EPG badge:** A small red **EPG** beside the signal figure when the programme you are watching has a guide, on air or over SRT: press EPG.
- **EPG:** The programme guide for the repeater you are watching, when it sends one (GB3OO does: now, next and the week ahead). Up and down move through it, with the details of each programme at the right; EPG again, TV or EXIT closes it. Also from the list and from **MENU, Programme guide**. Just after a repeater starts sending a guide, only now and next may show: the rest arrives within the hour, or at once if you tune the repeater again. Over SRT the guide comes from the stream itself (see [Watching over SRT](#watching-over-srt)). BATC streams carry no guide.
- **TV:** Back to the programme, from the guide, LynxFax or the list. **EXIT** goes back one step; **TV** goes straight to the picture.
- **Green and yellow:** The same repeater the other way, without going back to the list: **green** watches it on air, **yellow** its BATC stream (when it is streaming). Yellow again on the stream swaps between gstplayer and exteplayer3.
- **EXIT:** Back to the list.

### Watching over SRT

Some repeaters send their transmission over the internet too, through a [Lynx-Edge](https://github.com/G8YTZ/Lynx-Edge) Public viewing hub: GB3OO, and GB3JT (the development transmitter), at `watch.lynx-datv.uk`. Unlike the BATC streamer, SRT carries the transmission **exactly as sent**: the H.265 picture, every programme, the sound as transmitted and the programme guide. It needs the GStreamer SRT plugin, which the installer adds.

![The list: SRT marks a repeater whose SRT stream is live](docs/images/srt-repeater-list.jpg)

- **In the list:** **SRT** in the last column means the repeater's SRT stream is live; the panel says "Streaming now over SRT: yellow to watch". A repeater off air but streaming still shows, in white. **LIVE** is the BATC streamer, as before.
- **Yellow:** Plays the SRT stream when it is live, otherwise the BATC stream. **MENU** offers the BATC stream as well, for its chat.
- **Left and right:** The repeater's other programmes, as on air. GB3JT's second programme is an experimental 4K UHD (HEVC) channel, a carousel of stills.
- **The guide:** Enigma2 reads a guide only on air, so Lynx reads it from the SRT stream itself, every programme's at once, ahead of time while nothing plays. The **EPG** badge, **OK** for now and next, and the **EPG** key then work as on air. On a repeater watched for the first time, give it half a minute.

![Now and next on the Lynx bar, over SRT](docs/images/srt-now-and-next.jpg)

![The programme guide, read from the SRT stream](docs/images/srt-programme-guide.jpg)

- **How live is it:** Lynx checks which SRT streams are live when the list opens (if its last check is over a minute old) and every 30 minutes; **MENU, Check the SRT streams now** does it at once.
- **Off the box:** The same streams play in VLC on a computer (`srt://watch.lynx-datv.uk:8890?streamid=read:gb3oo`; `read:gb3jt-2` for GB3JT's UHD programme). VLC on an iPhone or iPad does not play SRT; Haivision Play Pro and Larix Player do.

### Recording to a USB stick

Put a USB stick in the box (FAT32, as sticks come, or ext4) and wait a few seconds.

**Formatting a stick:** If the box cannot open the stick (one prepared on a Mac often gives trouble), let Lynx format it: **blue** (Settings), then **yellow** (Format USB stick). Lynx names the stick, its size and what is on it, and asks before it erases anything. It only ever offers a USB stick: never the box's own storage, a hard disk or a memory card in the box's slot, and it asks you to take the others out if more than one stick is in. The stick becomes FAT32, which the box, a Mac and Windows all read. A few USB sticks describe themselves as hard disks; format those on a computer, as MS-DOS (FAT32).

- **RECORD:** Records what you are watching: on air, an SRT stream or a BATC stream. The Lynx bar shows **REC**, the callsign and the time so far. RECORD again asks whether to stop.
- **STOP:** Ends the recording and says how long it is.
- **Its name:** The repeater, then whatever the repeater's guide says is on. Where a repeater running Lynx-Tx puts the incoming station in its guide, the recording is named after the callsigns heard ("GB3JT: G8YTZ Justin, G4ABC Dave"), written when it ends. On air, Lynx hears them only while you watch what is being recorded. A BATC stream carries no guide, so it has the repeater's name alone.
- **FILE LIST** (or **PLAY**, or **MENU, Recordings**): The recordings on the stick, newest first. **PLAY** or **OK** plays one, with the box's own player: play, pause, stop and wind are on the remote's transport keys. The Lynx bar shows the recording's name, date, picture and sound, how far in you are, and the keys; **OK** hides it and brings it back. **FILE LIST** goes back to the recordings. **STOP**, **TV** or **EXIT** goes back to the live picture. **Blue** deletes one.
- **Changing repeater while recording:** On air, the recording holds the satellite tuner, so Lynx asks before it stops the recording to tune another repeater. You can watch a stream meanwhile, and go back on air to the repeater being recorded. Recording a stream leaves the tuner free, so you can watch anything.
- **It stops by itself** when the stick is nearly full or taken out, or after ten minutes without a signal, and keeps what it has. On a FAT32 stick, which holds files up to 4 GB, a long recording carries on in a second part.
- **A stream is fetched a second time** to record it, so it uses twice the download, and counts as a second viewer.

Nothing is converted: picture and sound are saved as they arrive, so 5.1 (AC-3) stays 5.1, and every sound track is kept. The recordings are ordinary transport streams (`.ts`) in the stick's `movie` folder: they play in VLC on a computer. Press STOP and wait a few seconds before taking the stick out.

**Leaving Lynx:** Only through **MENU, Leave Lynx**, so a stray press never throws you out. What is playing carries on.

**Using your TV's or amplifier's remote:** If the box is connected over HDMI to a TV or AV amplifier that supports HDMI-CEC, you can use that remote instead of the box's (tried with a Sony TV's remote, October 2026: everything worked, with **Return** for **EXIT**). Switch CEC on at both ends: on the box, **Menu, Setup, System, HDMI-CEC**; on the TV it often has a brand name (Anynet+ on Samsung, Bravia Sync on Sony, SimpLink on LG, VIERA Link on Panasonic). The arrows, **OK** and the colour buttons usually work the same. Some buttons are in different places or have other names: **EXIT** is often **Back** or **Return**, and **MENU** may be under **Tools**, **Options** or a long press. A few, such as **0** or **TEXT**, may not pass through at all: a Yamaha AV amplifier's remote (October 2026) works everything else but has no 0, its number keys being input selectors. Without **0**, update the stream status with **MENU, Update the BATC stream status now**; for typing the locator or a stream name, use the box's own remote.

**BATC Live:** Lynx also keeps a **BATC Live** channel list, refreshed every hour, so live streams can be watched from the box's ordinary channel list.

**Surround sound:** Repeaters and streams can carry 5.1 surround as Dolby Digital (AC-3); GB3OO's tests in October 2026 played in full 5.1 through Lynx. For surround to reach your TV or AV amplifier, the box must pass it on rather than mix it down: leave Lynx (**MENU, Leave Lynx**), then on the remote **Menu, Setup, Audio, Audio Settings, Audio Formats and Output**, set both **AC3 downmix** and **DTS downmix** to **No**, and press **Save**. With either left on, a 5.1 programme plays in stereo. Stereo programmes are not affected.

## 5. Troubleshooting

- **Lynx does not open when the box starts:** Switch on **Open Lynx at start-up** in Lynx's settings (**blue**).
- **The locator will not go in:** Some boxes put a space or a symbol before the 0 on the number keys. Lynx ignores those now; or press **TEXT** for the on-screen keyboard.
- **LNB supply off:** It applies from the next tune. It also cuts power to a satellite dish on the same tuner (for the satellite Lynx uses), so leave it on if the box watches satellite TV that way too.
- **"No tuner set up":** Tuner A is not configured, or (on a Combo box) the satellite tuner is not; see step 4 of setting up. Any satellite will do.
- **"The tuner's LNB is not a universal one":** The tuner is in Advanced mode with another LNB type. Set it to Simple, or the LNB to Universal LNB (9750 MHz).
- **"No signal" on a repeater you can receive:** Its listed symbol rate may be wrong. Use **MENU, Watch ... trying every symbol rate**.
- **Sound but no picture on a stream:** Lynx tries the other player by itself if there is still no picture after 12 s; you can also press **yellow** on the bar to do it, or select the stream again: these players can miss the picture when they join a stream between keyframes. A stream whose keyframes are far apart (GB3NQ, October 2026) can stay sound-only; that is for its keeper to fix.
- **Stereo only from a 5.1 programme:** The box is mixing it down. Set **AC3 downmix** and **DTS downmix** to **No** in its audio settings (see [Surround sound](#4-using-lynx)), and check that the TV or amplifier is set to receive surround over HDMI or optical.
- **Lynx's log:** On the box, `cat /tmp/lynx.log` (cleared at each restart). Include it when reporting a problem.

## Help and feedback

Report problems and ideas on the [GitHub issues page](https://github.com/G8YTZ/Lynx-Enigma2/issues), with your box, its OpenATV version (**Menu, Information, About**) and Lynx's log. Repeater details that are wrong are welcome too: the list is checked against the RSGB ETCC list and the BATC wiki, but symbol rates in particular change.

## For developers

Tests run on any PC: `python3 tests/test_plugin.py`. The code must run on Python 2.7 and 3, for older images. `CLAUDE.md` holds the working notes: how Enigma2 sees 23 cm, the box's quirks, and the decisions so far.

## Licence

GNU General Public License, version 2 or (at your option) any later version, like Enigma2 itself. See [LICENSE](LICENSE).

Justin Cockett, G8YTZ
