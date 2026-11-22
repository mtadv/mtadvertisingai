import re

from pathlib import Path

html_path = Path(__file__).resolve().parent / 'web' / 'index.html'
with open(html_path, 'r') as f:
    html = f.read()

# 1. Check if all nav buttons have the correct data-view attributes
expected_views = ['workspace', 'activity', 'agents', 'studio', 'connections']
for view in expected_views:
    pattern = rf'data-view="{view}"'
    if not re.search(pattern, html):
        print(f"❌ Missing nav button for view: {view}")
    else:
        print(f"✅ Nav button found for: {view}")

# 2. Check if corresponding sections exist with those IDs
for view in expected_views:
    pattern = rf'id="{view}" class="view'
    if not re.search(pattern, html):
        print(f"❌ Missing section for view: {view}")
    else:
        print(f"✅ Section found for: {view}")

# 3. Verify setView function exists and handles these views
if "function setView(view)" in html:
    print("✅ setView function is present in JavaScript")
else:
    print("❌ setView function is missing")

