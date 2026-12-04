# Space Out

Space Out is a disk-usage dashboard and cleaner for macOS. It shows where your space went (Docker, browser caches, app data, developer caches, leftovers from apps you removed, temporary files, the Trash) and lets you get it back from one window. Everything stays on your Mac, so there is no account and nothing is sent over the network.

## A quick tour

![The overview: free space, what uses the disk, worst offenders, an area per tile, and quick wins](docs/overview.png)

The overview is the first thing you see. The top row shows your free space, how much you can get back easily and how free space has changed over time. Below that, the colored bar splits the disk by area, and each tile is one area (Docker, Downloads, app caches and so on). The ▲ chip on a tile says how much it grew since the last scan, and the ✓ chip says how much of it is easy to reclaim.

The quickest way to free space is the **Quick wins** list on the right. Each row is a cache that rebuilds or re-downloads by itself, such as app caches, developer caches or Docker's build cache, and its **Clean** button empties it after asking you. **See items** under "Easy to reclaim" opens the full list.

![Pie chart of the whole disk](docs/pie.png)

**Pie chart** shows the same areas as a ring, with the size and share of each one, so you can see at a glance what takes the most room. Grey groups everything else, such as macOS itself, your media, the rest of your home folder and the Trash.

![History: used space by area across scans](docs/history.png)

**History** saves every scan and stacks the areas over time. The table on the right compares each area with the last scan and with the first one, which is how you spot a cache that keeps growing back.

![An area's drawer, with Uninstall and leftover detection](docs/drawer.png)

Opening a tile shows that area's **drawer**, with every item, its size, its age and how safe it is to remove. Here, in Apps & app data, **Uninstall** moves an app to the Trash together with the Library files that belong to it. Data from apps that are no longer installed is marked "No app found", and its **Trash** button moves it to the Trash, where you can still put it back.

![An area as a pie chart](docs/drawer-pie.png)

Some areas get their own clean-up buttons at the top of the drawer, and the drawer can show the area as a pie chart too. For Docker, **Clear build cache** is safe, **Remove unused images** means they download again when needed, and **Remove unused volumes** deletes the data inside them, so it is marked "Check first". Docker gives the space back to macOS gradually, so the free space can take a minute to catch up.

The screenshots use made-up data.

## Install

Download `Space Out.zip` from the [latest release](https://github.com/utopick/spaceout/releases/latest), unzip it and drag `Space Out.app` to Applications. It carries its own Python on Apple silicon (an Intel Mac needs `python3` installed).

The app isn't signed by a registered Apple developer, so macOS blocks the first launch. Open it once, dismiss the warning, then press **Open Anyway** in System Settings › Privacy & Security. For complete numbers, give it **Full Disk Access** (the System area has a button for it).

## How it works

![How Space Out works: the app window starts server.py on 127.0.0.1 and shows the dashboard, the page calls the server with a key, and the server scans and cleans the disk and keeps history and the key in ~/.space_out](docs/diagrams/spaceout-how-it-works.svg)

The app opens a window and starts a small server that only your Mac can reach. The server scans the disk, and the page shows the results. When you press Clean or Trash, the server only acts on paths that came from its own scan and that are inside your home folder, or temporary files of yours that nothing is using. Every action asks first, and your own files only ever go to the Trash.

## More

The [full guide](docs/GUIDE.md) covers what each part does, what it will and won't delete, how the server is locked down, running from source, building the app and the tests.

Deleting files is deleting files, so read the confirmation dialogs.
