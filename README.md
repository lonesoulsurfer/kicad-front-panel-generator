# KiCad Front Panel Generator

Panel Generator makes a front panel PCB from your KiCad PCB.

[![Download Panel Generator for Windows and Mac](https://img.shields.io/github/v/release/lonesoulsurfer/kicad-front-panel-generator?label=%E2%AC%87%20Download%20Panel%20Generator&style=for-the-badge&color=2563eb)](https://github.com/lonesoulsurfer/kicad-front-panel-generator/releases/latest)

**[⬇ Download Panel Generator](https://github.com/lonesoulsurfer/kicad-front-panel-generator/releases/latest)**: on that page, under **Assets**, click **`PanelGenerator-v…-windows.zip`** for Windows, or **`PanelGenerator-v…-mac.zip`** for a Mac (M1 or later).
⚠️ **Do not use the green *Code → Download ZIP* button.** That zip has only the source code. It does not have the app.

[![Sponsor lonesoulsurfer](https://img.shields.io/badge/%E2%99%A5%20Sponsor-lonesoulsurfer-db61a2?style=for-the-badge)](https://github.com/sponsors/lonesoulsurfer)

Panel Generator finds each pot, jack, switch, LED and screen on your board. It cuts a hole of the correct size in the correct position for each part. You can add labels, shapes, pictures and artwork, with a live preview. When the panel is correct, Panel Generator makes the gerbers for the PCB manufacturer. It also makes standard Eurorack panels (2HP to 42HP).

**📖 Step-by-step guide with pictures: [Front Panel Generator for KiCad on Instructables](https://www.instructables.com/Front-Panel-Generator-for-KiCad/)**

**▶ Watch the video: [Front Panel Design - Made Easy!](https://youtu.be/RBMhfjR1O0A)**

[![Front Panel Design - Made Easy! on YouTube](https://img.youtube.com/vi/RBMhfjR1O0A/hqdefault.jpg)](https://youtu.be/RBMhfjR1O0A)

![A finished panel in KiCad's 3D viewer](docs/images/finished_3d.png)

*The front panel for my Game of Life synth, in KiCad's 3D viewer. Panel Generator made all of it: the holes, labels, pot scales, boxes round the key functions and the glider.*

## What you need

- **Windows**, or a **Mac with Apple Silicon (M1 or later)**. There is no app for Intel Macs or Linux. To use the source code on them, see the [technical guide](docs/TECHNICAL.md#run-from-source-windows-macos-linux).
- **KiCad 9 or 10.**
- **[Inkscape](https://inkscape.org) 1.2 or later**, only if you draw your own artwork.

## Install

### Windows

1. **[Download Panel Generator](https://github.com/lonesoulsurfer/kicad-front-panel-generator/releases/latest).** Under **Assets**, click **`PanelGenerator-v…-windows.zip`**.
2. Unzip the file into a folder of your choice. Do not run the app from inside the zip.
3. Open the `PanelGenerator` folder and double-click **`PanelGenerator.exe`**. If Windows shows *"Windows protected your PC"*, click **More info**, then **Run anyway**. (The app does not have a paid signature certificate.)

### Mac (M1 or later)

1. Make sure that the **KiCad** folder is in **Applications**. If it is on the Desktop or in Downloads, drag it to **Applications**.
2. **[Download Panel Generator](https://github.com/lonesoulsurfer/kicad-front-panel-generator/releases/latest).** Under **Assets**, click **`PanelGenerator-v…-mac.zip`**, then double-click the zip to unzip it.
3. The first time, **right-click PanelGenerator.app** and click **Open**, then **Open** again. If the Mac still blocks it, go to **System Settings → Privacy & Security** and click **Open Anyway**. You do this one time only. (The app does not have a paid Apple signature.)

On a Mac, use **Option** for Alt and **Command** for Ctrl, and click with two fingers to right-click. To use your own font, double-click the font file and click **Install Font**.

### The button in KiCad

In Panel Generator, click **＋ Add an "Open Panel Generator" button to KiCad** (top left, below the name of your PCB). Close the KiCad PCB editor and open it again. The button is at the right end of the top toolbar, and it opens Panel Generator with the board that is open in KiCad. It works in KiCad 7 to 10. To remove it, click **－ Remove the "Open Panel Generator" button from KiCad** in the same place.

If you move the Panel Generator folder, open the app one time from the new folder, so that the button finds it again.

<details><summary>Install the button with KiCad's Plugin and Content Manager instead</summary>

**From a file:** in the Plugin and Content Manager, click **Install from File…**, select `KiCad-button-plugin.zip` from the Panel Generator folder, and click **Apply Pending Changes**.

**From the list of this project** (KiCad then shows new versions automatically): click **Manage…**, then **+**, paste `https://raw.githubusercontent.com/lonesoulsurfer/kicad-front-panel-generator/main/pcm/repository.json` and click **Save**. Select *Panel Generator (lonesoulsurfer)* at the top, click **Install** on **Panel Generator button**, then **Apply Pending Changes**.
</details>

### Footprint libraries (optional)

In KiCad, click **Preferences → Manage Footprint Libraries → Global Libraries**, and add `PanelParts.pretty` (extra panel holes, for example jacks and screws) and `Eurorack.pretty` (the Eurorack templates) from the Panel Generator folder.

## How to use it

The [Instructable](https://www.instructables.com/Front-Panel-Generator-for-KiCad/) shows each step with pictures. In short:

1. **Save your PCB in KiCad**, then open it in Panel Generator (with the KiCad button, or **Browse…**). The preview shows a panel with a hole for each part. When you save the PCB again, the preview updates.
2. **Panel tab:** set the size (extra round the PCB), the corners, case mounting holes and screw heads. Add **extra holes** for parts that are not on the PCB.
3. **Artwork tab:** select a **Style**, then add labels, pot scales, shapes round holes, boxes round rows of controls, a border, a title, your own text, lines and pictures. Drag items in the preview to move them; click an item to change it.
4. Check **Result** below the preview. Orange means "check this", red means a real problem.
5. Click **Generate panel**. Panel Generator makes the panel file and opens it in KiCad.
6. Click **Make gerbers** and upload the zip to JLCPCB, PCBWay or another PCB manufacturer. Order it as a usual 1.6 mm PCB.

![The preview after loading a PCB](docs/images/step1_preview.png)

## Features

- **Holes for each part**, sized from `panel_rules.json`. A part that Panel Generator does not know gets an orange box; draw its cutout on **User.1** in KiCad (in the footprint, so that every board that uses it gets the cutout).
- **Artwork made for you:** labels from the PCB, pot scales, rings, shapes round holes, filled output boxes, edge tabs for horizontal jacks, boxes round rows, borders and titles. Save your look as **My style** for the next PCB.
- **Your own text** (also several lines at once, lined up), lines, pictures and boxes round text. Characters that your font does not have (for example ▲ ▼) are taken from another font, so they print correctly.
- **Artwork from Inkscape:** Panel Generator makes a 1:1 Inkscape file with the holes in red. Black prints, white cuts out.
- **Measure:** a ruler that snaps to holes, edges and labels. Click its figure to move an item to an exact distance.
- **Several designs for one PCB:** under **Design**, click **New…** to try another look. The first design stays as it was.
- **A PCB that is itself the panel** (a watch face, a keypad): **Panel type → This PCB is the panel** keeps its edge, cutouts, pads and tracks, and adds only your artwork.
- **Back panels:** **New… → A back panel** makes a panel that covers the back of the PCB, with the same size and screw holes. You see it from behind; fit it with the printed side out.
- **Changes in KiCad are kept:** holes that you delete or change in the panel file, and text or drawings that you add on F.Silkscreen. The preview shows them, and Result checks them.
- **Checks:** material too thin near holes and edges, holes on top of each other, artwork under screw heads, and parts in the Eurorack rail areas.

## The Front Panel folder

Panel Generator keeps all its files in a `Front Panel` folder next to your PCB:

```
Front Panel/
  Front/                  the first design
    MySynth_panel.kicad_pcb       the panel: open this one in KiCad
    MySynth_panel.panelgen.json   its settings (keep it with the panel)
    Inkscape/             the template and your artwork file
    Gerbers/              the gerbers zip for the board house
    Backups/              the old panel, kept when you start again
  Back/                   another design, the same inside
  Pictures/               pictures you added (all designs use them)
  Deleted designs/        designs you deleted
```

## Eurorack

1. Start a new PCB in KiCad, and add the template for your size from `Eurorack.pretty` (for example `Eurorack_8HP`) at 0 degrees.
2. Put your pots, jacks and LEDs inside the PCB outline, save, and open the board in Panel Generator.

Panel Generator makes a standard 128.5 mm Eurorack panel with the correct width and rail holes (2 holes up to 9HP, 4 from 10HP). A part in a rail area shows in red.

![A Eurorack panel](docs/images/eurorack.png)

## Try it

[`examples/demo_synth`](examples/demo_synth) is a small synth board with 4 pots, 2 jacks, an LED and 8 keys. Open it in Panel Generator to try the functions before you use your own board.

## More information

- **[Instructables guide](https://www.instructables.com/Front-Panel-Generator-for-KiCad/):** each step, with pictures.
- **[Technical guide](docs/TECHNICAL.md):** the command line, how the cutout sizes are calculated, how to add your own parts in `panel_rules.json`, User.1 cutouts, part markers, and all the checks.
- **[Changelog](CHANGELOG.md):** what changed in each version.

## Support the project

Panel Generator is free for non-commercial use. I make it in my free time. If it helps you:

- **[Sponsor me on GitHub](https://github.com/sponsors/lonesoulsurfer).** You can give one time or each month.
- **Tell other people.** Show your panels, and put a link to this page in your project.
- **Report problems.** Open an issue, and attach the PCB file if possible.

## Licence

**Panel Generator is free for non-commercial use**, under the [PolyForm Noncommercial License 1.0.0](LICENSE). **You can sell the panels that you make with it**, for your own synths, kits and modules, also as a business. To sell the tool itself, or to get money for its use on other people's designs, you need a commercial licence: open an issue with the title *Commercial licence*. [LICENSING.md](LICENSING.md) gives the details in plain words.

Versions 0.26.0 and earlier have the MIT licence. The KiCad button plugin (the `kicad-plugin` folder) also has the MIT licence.
