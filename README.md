![SnapBelt. One custom workflow, all your images.](assets/banner.png)

Resize, edit, watermark and convert many images at once with one chain of steps. Works offline. Your photos never leave your computer.

**Contents:** [What it does](#what-it-does) · [Privacy](#privacy) · [Download](#download) · [How to use](#how-to-use) · [For developers](#for-developers)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screenshots/one-photo-dark.png">
  <img src="assets/screenshots/one-photo-light.png" alt="SnapBelt with One Photo open: the chain of steps on the left, a lake at sunset with a before and after slider, and a strip of photos below" width="840">
</picture>

## What it does

You build a chain of steps once. SnapBelt applies it to every image that you add. You see the result on your own photos before you save.

### Build a chain and see each step

Choose from 68 steps for size, colour, effects, text, frames, photo details and more. Every step shows the photo as it looks at that point. Compare before and after with a slider.

### Make several versions in one run

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screenshots/all-results-dark.png">
  <img src="assets/screenshots/all-results-light.png" alt="SnapBelt with All Results open: each photo beside its web copy and its framed, watermarked print, with one photo skipped by a filter" width="840">
</picture>

Add branches to a chain. One run can make small web copies, a watermarked set and a PDF from the same photos.

### Turn many photos into one file

Make a PDF, a contact sheet, an animated GIF or a panorama. Join the parts of a large scan into one picture.

### Know what will happen first

SnapBelt shows how many files are new, replaced or moved before it saves. Your originals stay as they are unless you choose otherwise. Undo puts back the exact originals.

> [!TIP]
> Always keep a backup copy of your images. This is a good habit with any photo app.

### Open almost any image

Open JPEG, PNG, HEIC, AVIF, WebP, TIFF, GIF, BMP, camera RAW, PDF and SVG. Each page of a PDF becomes its own image.

## Privacy

- Your photos never leave your computer.
- SnapBelt works without an internet connection.
- There are no accounts, no tracking and no adverts.
- Your settings, the log file and the files for Undo stay in the `SnapBelt-data` folder next to the app.
- When you select the version number or **Check for Updates…**, the app asks GitHub (api.github.com) for the latest version. It sends the app's name and version. It never checks by itself.
- **Report a Problem…** opens a page on GitHub in your browser. The link contains only the app version and your system version. Nothing is sent until you submit it there.
- The log file records what the app did, with file and folder names. It never leaves your computer unless you share it.

## Download

You need Windows 10 or later, a Mac with Apple silicon and macOS 15 or later, or Ubuntu 24.04 or a similar Linux.

1. Open the [Releases page](https://github.com/TariqMK/SnapBelt/releases).
2. Download the file for your system:
   - Windows: the file that ends in `windows-x64.exe`
   - Mac: the file that ends in `macos-arm64.zip`
   - Linux: the file that ends in `linux-x64.tar.gz`
3. On Mac and Linux, open the download to unpack it.
4. Move SnapBelt to a folder of its own, for example a folder named `SnapBelt` in your Documents.
5. Open SnapBelt.

### Opening on macOS

SnapBelt isn't notarised by Apple, so macOS shows a warning the first time you open it. This is expected and doesn't mean the app is harmful.

1. Open SnapBelt and click **Done** on the warning.
2. Open **System Settings → Privacy & Security**, scroll down to the message saying "SnapBelt" was blocked, and click **Open Anyway**.
3. Enter your password, then click **Open** on the next prompt. You only need to do this once.

<details>
<summary>If you use Terminal</summary>

You can run this instead:

    xattr -dr com.apple.quarantine "/Applications/SnapBelt.app"

Change the path if SnapBelt is in another folder.

</details>

### Removing it

1. Close SnapBelt.
2. Delete the app and the `SnapBelt-data` folder next to it.

## How to use

### Change many photos

1. Drop photos or folders on the window, or select **Add Photos** or **Add Folder**.
2. Select **Add Step** and choose a step. To start from a finished chain, select **Ready-Made Chains**.
3. Change the settings of the step. The picture shows the result.
4. Add more steps if you need them.
5. Add a **Save** step at the end.
6. Read the line next to **Save Photos**. It says what will happen.
7. Select **Save Photos**.

> [!NOTE]
> A chain cannot run until it saves its changes. If a Save step is missing, SnapBelt shows a reminder at the end of the chain. Select **Add Save** in the reminder to add the step.

To add more photos later, open the **Add** menu.

Select the top of an open step to hide its settings. Select it again to show them.

New files go into a folder named `SnapBelt` next to each photo. To change this, open the **Save** step and select **Choose Folder…**.

> [!NOTE]
> Select **Undo Save** to go back. Later, select **File > Undo Last Save…**. New files move to the Trash or Recycle Bin, and originals return.

### Remove a step

1. Select the step.
2. Select the bin button, or press Delete.

Select **Edit > Undo** to put the step back.

> [!NOTE]
> **Clear Chain** removes every step and starts a new chain. **Edit > Undo** cannot bring the steps back. SnapBelt asks first if the chain has changes that are not saved.

### Make photos smaller or larger by a percentage

1. Select **Add Step**, then **Resize**.
2. In **Resize by**, select **Percent smaller** or **Percent larger**.
3. Type the percentage. For example, 40 % smaller makes a photo of 1000 px 600 px wide.

The width and the height change by the same percentage. To set an exact size, select **Width and height**.

### Make several versions with branches

1. Select **Add Branch** and type a name, for example `Web`.
2. Select **Add Step** in the new branch and choose a step.
3. Select **Add Save** at the end of the branch. Each branch needs its own **Save** step.
4. Repeat these steps for each version.

Steps above the branches change every version. Steps in a branch change only that version.

- To hide the steps of a branch, select its name. Select it again to show them.
- To move a branch, drag its name. You can also select **⋯**, then **Move Branch Up** or **Move Branch Down**.

### Save only some of the photos

1. Select **Add Step**, then **Filter**.
2. Choose a detail, a comparison and a value. For example: **Width**, **is at least**, **2400 px**.
3. Select **Add Condition** if you need more than one.

The step shows how many photos match. Photos that do not match skip the steps after the filter.

### Look closely at a photo

Select **100 %** below the photo to see it at full size. Drag the photo to move it. Select **Fit** to see all of it.

### Use a chain again

A chain file keeps your steps. It has no photos in it.

1. Select **Save Chain** and choose a place.
2. Next time, drop the chain file on the window. You can also open the menu with the chain's name and select **Open Recent**.

### Open PDF and SVG files

PDF and SVG files have no size in pixels. SnapBelt opens them with a longest side of 3000 pixels.

1. Select **Chain > Size for PDF and SVG…**.
2. Type the longest side in pixels.
3. Select **OK**.

The chain file keeps this size. SnapBelt does not open a PDF that needs a password.

### Check for updates

1. Select the version number at the bottom left of the window.
2. If there is a newer version, select **Open Release Page**.

> [!IMPORTANT]
> Close SnapBelt before you replace it with a new version. Keep the `SnapBelt-data` folder in the same place.

### Report a problem

1. Select **Help > Report a Problem…**. A form opens in your browser.
2. Describe what happened, then submit the form.

You need a free GitHub account. The log file helps to find the cause. Select **Help > View Logs** to find it. It contains file and folder names.

Without the app, use these links: [report a bug](https://github.com/TariqMK/SnapBelt/issues/new?template=bug.yml) or [suggest an idea](https://github.com/TariqMK/SnapBelt/issues/new?template=idea.yml).

## For developers

Building the app yourself or changing it? Everything you need is below.

<details>
<summary><strong>Run from source</strong></summary>

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.13 if needed.

1. Get the code: `git clone https://github.com/TariqMK/SnapBelt.git`
2. Open the folder: `cd SnapBelt`
3. Start the app: `uv run snapbelt`

</details>

<details>
<summary><strong>Run the tests</strong></summary>

```bash
uv run pytest
uv run ruff check .
```

The tests need no display and no internet connection. `uv run snapbelt --self-test` checks a finished build in the same way as the release workflow.

</details>

<details>
<summary><strong>Command line</strong></summary>

The app is also a command line tool. Save a chain in the window, then run it from a script.

```bash
SnapBelt run web.snapbelt photos/ --subfolders --out results/
SnapBelt run web.snapbelt photos/ --check
SnapBelt undo
SnapBelt steps
```

- On a Mac, the program is `SnapBelt.app/Contents/MacOS/SnapBelt`.
- `--check` shows what would happen and changes nothing.
- `--allow-replace`, `--allow-move` and `--allow-delete` are needed before a chain can change originals.
- The exit code is 0 if everything was saved. `SnapBelt run --help` lists every option.

</details>

<details>
<summary><strong>Update the screenshots</strong></summary>

Run this after a change to the window:

```bash
uv run python assets/make_screenshots.py
```

It opens the real app with made-up photos and saves the images in `assets/screenshots/`. It does not read your photos or settings.

To rebuild the icon files, the banner, the social card and the brand board, run `uv run python assets/make_assets.py`.

</details>

<details>
<summary><strong>Creating a Release</strong></summary>

The **Release** workflow builds SnapBelt for Windows x64, macOS Apple silicon and Linux x64. It needs no secrets.

1. Open **Actions > Release** on GitHub and select **Run workflow**.
2. Choose the branch. `main` makes a normal release.
3. Choose the release type:
   - **draft**: a release that only you can see
   - **public**: a published release
   - **test**: builds and checks all three systems, and makes no version, tag or release
4. Choose **patch**, **minor** or **major**.

Run the **test** type once after a change to the workflow.

- The version is the next number after the highest existing tag or release. Drafts count.
- The tests run first. The tag and the release are made only after all three builds pass their self-test.
- The workflow writes the licence notices of all bundled software into the app. It never commits to a branch.

**Branch builds:** choose another branch to make a build such as `v1.5.0-new-sync.1`. A public branch build is marked as a pre-release. It is never offered as the latest version.

</details>

SnapBelt is free software under the [GNU General Public License v3](LICENSE).
