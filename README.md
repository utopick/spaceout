# Space Out

Space Out is a disk-usage dashboard and cleaner for macOS. It shows where your space went (Docker, browser caches, app data, developer caches, leftovers from apps you removed, the Trash) and lets you get it back from one window. Everything stays on your Mac, so there is no account and nothing is sent over the network.

![The overview: free space, what uses the disk, worst offenders, an area per tile, and quick wins](docs/overview.png)

| | |
|---|---|
| ![Pie chart of the whole disk](docs/pie.png) | ![History: used space by area across scans](docs/history.png) |
| ![An area's drawer, with Uninstall and leftover detection](docs/drawer.png) | ![An area as a pie chart](docs/drawer-pie.png) |

The screenshots use made-up data.

## Install

Download `Space Out.zip` from the [latest release](https://github.com/utopick/spaceout/releases/latest), unzip it and drag `Space Out.app` to Applications. It carries its own Python on Apple silicon (an Intel Mac needs `python3` installed).

The app isn't signed by a registered Apple developer, so macOS blocks the first launch. Open it once, dismiss the warning, then press **Open Anyway** in System Settings › Privacy & Security. For complete numbers, give it **Full Disk Access** (the System area has a button for it).

## How it works

```mermaid
flowchart LR
    App["Space Out.app<br/>(window)"] -->|starts, hands over the key| Server["server.py<br/>on 127.0.0.1"]
    App --> Page["index.html<br/>dashboard"]
    Page -->|requests with the key| Server
    Server -->|scans| Disk[("Your disk")]
    Server -->|Clear caches / move to Trash,<br/>only paths it scanned| Disk
    Server <--> Data["~/.space_out<br/>history and key"]
```

The app opens a window and starts a small server that only your Mac can reach. The server scans the disk, and the page shows the results. When you press Clean or Trash, the server only acts on paths that came from its own scan and that are inside your home folder. Every action asks first, and your own files only ever go to the Trash.

## More

The [full guide](docs/GUIDE.md) covers what each part does, what it will and won't delete, how the server is locked down, running from source, building the app and the tests.

Deleting files is deleting files, so read the confirmation dialogs.
