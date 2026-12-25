# Working on ios-tucana

- Read `docs/TUCANA_PORT.md` first for target hardware facts, source references, blockers and the safe bring-up sequence.
- Read `NOTES.md` next. Its first section is the active Tucana handoff; the older body is historical ios-sweet engineering history and is not proof of Tucana hardware behavior.
- The current source tree is inherited from ios-sweet. Treat Sweet-specific constants, drivers, boot measurements and phone results as Sweet-only unless independently verified on Tucana.
- Update the active handoff in `NOTES.md` after each milestone and before stopping. Record commits, CI run IDs, exact build/boot results and unfinished work. Distinguish observations from guesses.
- Commit completed changes. Use GitHub Actions for kernel builds. Do not trigger a SWEET machine-config build and call it a Tucana build.
- Device bring-up uses temporary `fastboot boot` images. Preserve Android and partition backups. Never change GPT or flash bootloader, recovery, modem, persist or other critical partitions. The existing ios-sweet userdata-root procedure is destructive and is NOT authorized for Tucana.
- Before any destructive step, obtain explicit confirmation. Keep device dumps, serials, calibration data and downloaded Apple artifacts out of git.
