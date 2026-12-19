# Santa’s Pixel Atelier

A Christmas workshop for garment marker making. The Resonance team’s Rust solver places complete sets of pieces on a fabric sheet. The objective is to fit more complete sets while preserving the shape of each piece and a minimum gap of 1 mm between pieces.

[Open Santa’s Pixel Atelier](https://santas-pixel-atelier-iu.vercel.app/)

## Try the atelier

Open **How to play** for the cutting rules and suggested order. Choose **Start puzzle** to place two stockings and a scarf. Tap a pattern, rotate it as needed, then tap the cloth. Undo a move or reset the board at any time. **Compare layouts** shows a real solution computed by the solver on the same 420 × 320 mm scrap. It passed the Python checker. The grid is a simplified placement tool.

**Watch demo** opens on empty fabric. Click **Place first piece** or press the right arrow. Use the left arrow to go back. **Auto-play** lets the six elves deliver the pieces. Once the elves finish the first outfit at step 15, playback switches to 2× and zooms out to the whole sheet on the next step. On the last step, **Get letter** brings up a sealed envelope. Click it to read the note from Santa & Resonance team.

The 46-step demonstration is a teaching reconstruction. The first 15 pieces use the coordinates of outfit 1 in the 24-outfit record, shown largest first. Later steps add one outfit at a time from the next available saved layout. Changes between records can reposition earlier pieces. Only 24, 25, 30, 31 and 32 are saved checkpoints with original timestamps and checker results. The other steps use estimated area and have no separate checker claims. The demo runs separately from the solver. No provisional frames are exported during a search.

The music box plays a synthesized arrangement of Jingle Bells after the first interaction. The music and effects controls work separately, remember your preferences locally and suspend audio when the tab is hidden. **Run solver** starts a new search on the web or opens the local full solver when served by Python.

### Review links

Open [How to play](https://santas-pixel-atelier-iu.vercel.app/how-to-play), [the puzzle](https://santas-pixel-atelier-iu.vercel.app/puzzle), [the example solution](https://santas-pixel-atelier-iu.vercel.app/compare), [the step-by-step demo](https://santas-pixel-atelier-iu.vercel.app/demo), [the timeline](https://santas-pixel-atelier-iu.vercel.app/timeline), [validation](https://santas-pixel-atelier-iu.vercel.app/checks), [the live solver](https://santas-pixel-atelier-iu.vercel.app/solver) or [Santa’s envelope](https://santas-pixel-atelier-iu.vercel.app/letter). Share the demo URL to preserve a step, for example [the first completed outfit](https://santas-pixel-atelier-iu.vercel.app/demo?step=15). The URL never includes private file contents, live results or manual placements.

### Run on Vercel

Try **Case 531**, **Open files** or **Open folder**. Check the patterns you want to run. Set a seed and a time limit of 1–5 seconds per file. The server advertises the available thread count, capped at two per worker. Each request runs the team's compiled Linux binary on one pattern.

- **One file** shows the final layout and offers **Save layout JSON**.
- **Multiple files** use one or two parallel workers. The progress bar counts completed attempts, including failures. Keep the tab open. **Stop queue** lets active requests finish and skips the rest. **Download ZIP** includes successful outputs only. A batch accepts up to 1,000 selected JSON files.

Check new results independently before use. The historical replay checks only cover the saved layouts.

The API accepts 6000 × 1500 mm inputs up to 64 KB with at most 20 polygon types, 40 total pieces per set, 100 vertices per piece and 1,100 possible placements by area. Use simple nondegenerate polygons with string IDs. File contents go to the hosting provider. The handler creates and removes a separate temporary directory per request. Keep confidential data offline.

### Deploy your own copy

From a checkout of [the team repository](https://github.com/phucvo-nino-nvd/marker-making/tree/53a3b260b0142582be4d227b67f4ed4323f2fce3) with this interface applied, build the Linux x86-64 binary as shown below. With Node.js and Vercel CLI installed, package into an **empty folder outside the repository**. Keep its Vercel credentials private.

```sh
node web/build.mjs ../atelier-deploy/.vercel/output
cd ../atelier-deploy
vercel login
vercel link
vercel deploy --prebuilt --prod
```

For a temporary preview without an account, use `vercel deploy --prebuilt --temporary` in an unlinked deployment folder. Claim it before the deadline printed by Vercel. Check the resulting Production URL before sharing. Consider platform rate limits and a spending cap before sharing widely. The API limits concurrent searches within each instance only.

## Build and run

Use Linux x86-64 or Ubuntu under WSL 2. Start in the project root. Python 3.12, Rust 1.99.1 and the musl target were used to verify this build. The first build needs internet access for dependencies.

Install the system packages on Ubuntu if needed.

```sh
sudo apt-get update
sudo apt-get install -y build-essential python3-venv musl-tools cmake curl binutils
```

Install [rustup](https://rustup.rs/) if it is missing. Then prepare the virtual environment and the binary.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
rustup toolchain install 1.99.1 --profile minimal
rustup target add --toolchain 1.99.1 x86_64-unknown-linux-musl
sh build.sh
```

Start the server with the team’s command.

```sh
.venv/bin/python frontend/server.py
```

Open [the village](http://127.0.0.1:8000/). Keep the terminal open while solving. Press Ctrl+C to stop the service. To use a different port, run `PORT=8080 .venv/bin/python frontend/server.py` and open [port 8080](http://127.0.0.1:8080/).

The server listens on loopback. It has one shared job queue and no user accounts. Keep it local. Use trusted input files. Save outputs before restarting the server or reusing a filename.

### First local run

1. Choose **Run solver → Load case 531**. Alternatively, use **Open files** or **Open folder** and select one or more instance JSON files with distinct names.
2. For a quick check, set **Time limit** to 5 seconds, **Threads per worker** to 1 and **Parallel workers** to 1. Choose **Run**. The default time limit is 110 seconds. The local server uses its available CPU count to suggest worker settings and cap concurrent threads.
3. Select one file to see its **Best valid layout** or several files for the batch progress and totals. **Stop** interrupts active jobs and cancels queued jobs.
4. Choose **Download submission** to save one JSON file or a ZIP of valid results from a batch. The download does not submit anything to the event.

The local workspace uses the repository’s Python checker. Its status is separate from the two historical checks shown in the replay. The area-based maximum ignores packing geometry and spacing.

## Explore the replay

Case 531, seed 5101, comes from the team’s Kaggle benchmark of Phúc’s solver at `c25549c3`. The replay contains five saved layouts with **24, 25, 30, 31 and 32 complete sets**. The last one contains 480 pieces. The solver saved it at 41.91 s and exited at 41.93 s. Playback speeds up after the first outfit. Different seeds, budgets and machines may produce different results.

- Select a piece to highlight its whole set. Use **By piece** or **By outfit** to switch colors. Zoom and drag to inspect a layout.
- Use **Timeline** to inspect intermediate results. **Checks** from the cutting table follows the selected step.
- Times and areas come from the original run. The sketch uses rounded display coordinates. The Python checker and the event demo worker evaluated the original outputs. This is not a ruling from the competition judges.
- Use the arrow keys and Enter in the village. Use Escape to return from a view. The scenery respects reduced motion and has a pause button. The snowman marks improvements during playback.

## Verify locally

From the project root, after building, run the Python checks and the Rust tests.

```sh
PYTHONPATH=. .venv/bin/python test/test_checker.py
PYTHONPATH=. .venv/bin/python test/test_solver.py
cargo test --locked --release --manifest-path solver/Cargo.toml
```

To validate a downloaded solution, replace the last path with your file.

```sh
.venv/bin/python checker.py data/train/set_000531.json /path/to/solution.json
```

## Hosting and project layout

The web integration starts from [marker-making at 53a3b260](https://github.com/phucvo-nino-nvd/marker-making/tree/53a3b260b0142582be4d227b67f4ed4323f2fce3). The Rust source matches that revision, including the removal of live SVG export.

- `frontend/index.html`, `village.css`, `village.js`, `village.png`, `snowman.svg`, `workshop.css`, `workshop.js`, `replay.js` and `pixel-license.txt` provide the visuals, game and replay. Pixelify Sans, Fraunces and Nunito are embedded in the stylesheets. Their SIL Open Font Licenses are included in `pixel-license.txt`. Opening the HTML directly allows offline play and replay.
- `frontend/server.py` serves the same files locally, enables the live solver link and manages jobs. `frontend/solver.html` is the live interface. A static host cannot launch the Linux executable.
- `solver/bin/nest` is the executable produced on Linux. `solver/` contains Rust sources, dependency manifests, notices and the patched geometry libraries.
- `data/train/` contains the training instances. Only case 531 is packaged in the private server function alongside the executable and `web/solve.cjs`. The static assets exclude the binary, dataset and Python environment.

The village illustration was generated with OpenAI image generation. The English interface, motion effects, snowman and integration were developed with AI assistance. Preserve the upstream license files and patch notes when distributing the solver. Consult the competition rules for source and AI disclosures.
