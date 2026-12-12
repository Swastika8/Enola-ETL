# Portable ENOLA for Windows

**[Download ENOLA for Windows x64 · ZIP · 119 MB](https://github.com/Swastika8/Enola-ETL/releases/download/v1.0.0/ENOLA-Windows-x64.zip)** · [Release notes and SHA-256](https://github.com/Swastika8/Enola-ETL/releases/tag/v1.0.0)

Extract the entire ZIP into a writable folder and double-click `ENOLA.exe`. The launcher starts a loopback server and opens the portal in your default browser. Use **Exit ENOLA** in the Windows notification area to stop it.

The default SQLite database is `data/enola_studio.db` inside the extracted folder. Local mode gives the Windows user both import and review roles. Follow the [sample import walkthrough](../README.md#try-the-sample-import) using the two workbooks in `examples`. The ZIP also includes [START-HERE.txt](START-HERE.txt).

## Build the ZIP

Run this from the repository root on Windows x64 with Python 3.11 or newer and pip available. The build uses the Windows .NET Framework compiler for the launcher.

```powershell
python portable/build.py
```

The script verifies the Python 3.14.11 runtime download, bundles dependencies, and builds `portable/dist/ENOLA-Windows-x64.zip`. It starts the launcher from a fresh extraction and runs the five-row Excel import using the bundled Python. The output ZIP contains the application, the examples, and the user instructions. [Python Windows release manifest](https://www.python.org/ftp/python/3.14.11/windows-3.14.11.json)

You can also run **Actions → Build Windows portable ZIP → Run workflow** in GitHub. Open the completed run and download the ZIP from **Artifacts**.

The launcher build is unsigned. Keep the build source in Git and attach the generated ZIP to a GitHub Release for distribution. [GitHub release assets](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)
