# Setup guide — marketforviral.com (no coding needed)

## Step 1 — Put the code on GitHub  (I can do this for you once you say yes)
Repository: `github.com/DOCVIR/marketforviral`. It must be **Public** for free website hosting.

## Step 2 — Turn on the website (GitHub Pages)
1. Open the repository → **Settings** → **Pages** (left menu).
2. Under **Build and deployment**: Source = **Deploy from a branch**, Branch = **main**, Folder = **/docs** → **Save**.
3. In **Custom domain** type `marketforviral.com` → **Save**.
4. After the DNS step below works, tick **Enforce HTTPS** (may take up to 24 h to become clickable).

## Step 3 — Point your domain to GitHub (at GoDaddy / Hostinger / Namecheap etc.)
Open your domain's **DNS settings**, delete any old `A` record for `@`, then add:

| Type | Name/Host | Value |
|---|---|---|
| A | @ | 185.199.108.153 |
| A | @ | 185.199.109.153 |
| A | @ | 185.199.110.153 |
| A | @ | 185.199.111.153 |
| CNAME | www | docvir.github.io |

DNS changes take 15 minutes to a few hours.

## Step 4 — First data run
Repository → **Actions** tab → if asked, click **"I understand my workflows, go ahead and enable them"** →
**Daily NSE scan** → **Run workflow** → green button. Takes about 3–5 minutes.
After that it runs by itself every weekday from 4:30 PM IST.

## If something goes wrong
Actions tab → click the red ❌ run → open **Run the scanner** to read the message. Send me a screenshot.
