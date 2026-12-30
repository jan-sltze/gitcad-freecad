# GoodRev for FreeCAD

English · [Deutsch](README.de.md)

Upload new revisions to [GoodRev](https://goodrev.de/en?ref=freecad-repo) straight from FreeCAD and get what others have changed. Needs FreeCAD 1.0 or newer.

![FreeCAD with the GoodRev panel on the right](bilder/panel-en.png)

## Install

Takes about two minutes.

1. In FreeCAD, open **Edit > Preferences > Addon Manager** (Mac: **FreeCAD > Preferences**).
2. Under **Custom repositories**, click the green plus and enter:

   | Field | Value |
   |---|---|
   | Repository URL | `https://github.com/jan-sltze/gitcad-freecad` |
   | Branch | `main` |

   ![Addon Manager preferences with the green plus](bilder/einstellungen.png)

3. Close with **OK**, then open **Tools > Addon manager**, click **GoodRev** and **Install**. In FreeCAD 1.0 the entry is called `gitcad-freecad`.

   ![GoodRev in the list of the Addon Manager](bilder/addon-manager.png)

4. If you copied the plugin by hand earlier, delete the old folder `GitCAD` in the folder `Mod`. Otherwise you have it twice.
5. Restart FreeCAD and choose **GoodRev** in the workbench selector at the top.

## Use

1. In the panel, click **Connect to GoodRev**. Your browser opens goodrev.de: if it shows the same code as the panel, click **Allow**. The server likes to sleep, waking it up takes up to a minute. If no browser opens, you can also use an API key from the settings on goodrev.de.
2. Choose a project. The panel remembers it for the folder. New files go to `CAD/` in the project if it has that folder, otherwise to the top level.
3. Save your file, briefly describe what is new, and click **Commit & Push**.

Only changed files are uploaded, all other files in the project stay.

**Assemblies:** If the project lacks a part your assembly needs, the panel names the file. If it is on your computer, one click on **Upload missing parts** is enough.

**Working with others?** If someone else has changed the file in the meantime, the panel asks. Look at the other revision in the browser before you click **Upload anyway**. It stays in the history. Locked files are marked in the list, only the person who locked them can upload them.

## Get newer files

If someone has changed a file, the panel tells you: “Bracket.FCStd: Ben uploaded Revision 7”. **What is different?** shows the revision in the browser, **Get** downloads it. If the file is open, FreeCAD shows the new version afterwards.

- **Both changed?** Then the panel asks: **Save next to mine** adds the other version as `Bracket (Revision 7).FCStd`, **Replace mine** swaps yours. Unless you choose, your file stays as it is.
- **Get whole project** puts it on your computer with all its folders, so assemblies find their parts right away. From then on the panel tells you what is newer anywhere in the project, and **Get all** takes everything you have not changed yourself.
- **Copies:** Every replaced version is kept in `.gitcad/vorher/` next to the file (“vorher” is German for “before”), the last five stay.
- **Deleted in the project?** The panel only names the file, it deletes nothing on your computer.
- **When it checks:** when you open a file, when you open the panel, and with **Check for updates**. Not by itself in between.
- A STEP file attached to an `.ipt` or `.sldprt` as its companion is not included. You can get it on the website.

## Who is working on what?

If the open file is locked, the panel says so at the top: “**Ben is working on Bracket.FCStd**, locked until tomorrow at 14:00”. Locked parts of your assembly are listed below if they are open too. If the panel is closed, the message briefly appears in the status bar.

- **I'm working on it** locks the open file for others for 24 hours and then gets the latest revision. If someone was faster, nothing is downloaded.
- **Never mind** removes your lock again.
- **Done, unlock** is a tick box when you upload. Without it the file stays locked for you for another 24 hours.
- **Connected for a while?** Then the plugin asks for a new permission in the browser once, the first time you lock a file.
- **No message does not mean “free”.** The panel only asks when you open something and with **Check for updates**, and without internet it shows nothing.

## Update and remove

- **Update:** Check for updates in the Addon Manager, then restart FreeCAD.
- **Remove:** In the Addon Manager, click **GoodRev** and **Uninstall**. Newer versions ask whether a script may run: choose **Run Script**, it deletes the API key from your computer. Your files and everything on goodrev.de stay. The folder `.gitcad` next to your files stays too, you can delete it.

## Good to know

- **Language:** The plugin speaks German if FreeCAD is set to German, otherwise English. A new language applies after a restart.
- **The key is stored in plain text** in the FreeCAD settings (`user.cfg`) on your computer. It can only read projects, upload revisions and lock files for you, it never removes the locks of others. If you lose the computer, delete the key on goodrev.de.
- **What counts as a change:** dimensions, sketches, features, materials and imported shapes. Colours, camera and visibility do not count.
- **New FreeCAD version:** FreeCAD converts the file the first time you save it. It then counts as changed once.
- **`.gitcad/state.json`** next to your files is the plugin's notebook. If you delete it, all files count as new again. When you upload, the server notices what it already has and asks before it replaces anything else.

## Structure

The code and its comments are in German.

| File | Job |
|---|---|
| `uninstall.py` | removes the API key when the addon is uninstalled |
| `InitGui.py` | registers the workbench with FreeCAD |
| `gitcad_addon/panel.py` | user interface and flow |
| `gitcad_addon/api.py` | talks to the server, knows neither FreeCAD nor Qt |
| `gitcad_addon/fetch.py` | compares with the project, downloads and swaps files, knows neither FreeCAD nor Qt |
| `gitcad_addon/locks.py` | decides what the panel says about locks, knows neither FreeCAD nor Qt |
| `gitcad_addon/background.py` | background thread, so FreeCAD never freezes |
| `gitcad_addon/content_hash.py` | fingerprint of an `.FCStd` without timestamps and display settings |
| `gitcad_addon/state.py` | the notebook `.gitcad/state.json` |
| `gitcad_addon/texts.py` | all texts in English, `server_en.json` holds those of the server |
| `gitcad_addon/observer.py` | reports saving, opening and switching |

Never touch FreeCAD or the panel from the background thread, that crashes.

For a local server, in the Python console:
```python
App.ParamGet("User parameter:BaseApp/Preferences/Mod/GitCAD").SetString("Server", "http://localhost:3000")
```
