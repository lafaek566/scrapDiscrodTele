import json


HTML_TMPL = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Export Viewer</title>
  <style>body{font-family:Inter,Arial,Helvetica,sans-serif;padding:18px;} .msg{border-bottom:1px solid #eee;padding:8px 0}</style>
</head>
<body>
  <h1>Export Viewer</h1>
  <div id="viewer"></div>
  <script id="export-data" type="application/json">%s</script>
  <script>
  const data = JSON.parse(document.getElementById('export-data').textContent);
  const v = document.getElementById('viewer');
  const msgs = data.messages;
  msgs.sort((a,b)=> new Date(a.message_timestamp) - new Date(b.message_timestamp));
  for(const m of msgs){
    const d = document.createElement('div');
    d.className='msg';
    d.innerHTML = `<strong>${m.author_display}</strong> <small>${m.message_timestamp}</small><div>${m.content_text.replace(/\n/g,'<br/>')}</div>`;
    v.appendChild(d);
  }
  </script>
</body>
</html>
"""


def write_html_export(export_meta, messages, media_index, out_path):
    obj = {
        'export_meta': export_meta,
        'messages': messages,
        'media_index': media_index,
    }
    payload = json.dumps(obj, ensure_ascii=False)
    html = HTML_TMPL % payload.replace('</', '<\/')
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(html)
