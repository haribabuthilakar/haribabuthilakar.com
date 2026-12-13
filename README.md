# Haribabu Thilakar — Blog

Static Astro blog hosted on GitHub Pages at `https://haribabuthilakar.com`.

## Quick Start

1. Install Node dependencies:
   ```powershell
   npm install
   ```
2. Run the unified migration script directly against your exports (supports `.zip` archives directly):
   ```powershell
   pip install beautifulsoup4 lxml markdownify requests python-dateutil
   python scripts/migrate.py --wp path\to\wordpress.xml --blogger path\to\blogger-takeout.zip --quora path\to\quora-export.zip
   ```
3. Preview locally:
   ```powershell
   npm run dev
   ```
4. Update `YOUR_BUTTONDOWN_USERNAME` in `src/components/SubscribeBox.astro` with your Buttondown handle.
5. Push to GitHub `main` branch to trigger automatic deployment via `.github/workflows/deploy.yml`.
