#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
小花老師的花曆 — 一次更新全部

用法（在 smallflower-web 資料夾裡執行）：
    python3 tools/update.py

它會去 ~/Documents/花曆更新/ 找這些東西，有就用新的，沒有就沿用上次的：

    花曆更新/
    ├── 主檔.xlsx            從 Google 試算表下載（檔案 → 下載 → Excel）
    ├── 地圖/*.kml           從 My Maps 匯出
    ├── 照片/<花名>/*.jpg    自己補的照片
    ├── 待標註/              這個月拍的照片，先跑 tools/label.py 標花名
    ├── 新增記錄.json        標註工具匯出的檔案，會自動收進觀測記錄
    └── FB匯出/              解壓後的 this_profile.. 資料夾（或捷徑）

每個月的流程：
    1. 把這個月的照片放進 待標註/
    2. python3 tools/label.py          → 打開 ~/Documents/花曆標註/標註.html 標花名
    3. 匯出的 新增記錄.json 放到 花曆更新/
    4. python3 tools/update.py
    5. npm run build && git add -A && git commit -m "更新" && git push

跑完之後：
    npm run build && git add -A && git commit -m "更新" && git push
"""
import os, sys, csv, json, glob, re, shutil, subprocess, collections, datetime, time
import hashlib, urllib.parse
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'tools/data')          # 上次用過的基準檔
IN = os.path.expanduser('~/Documents/花曆更新')
SLUG = 'tpbg'
CUTOFF = '2025-09-21'                            # 這天之後拍到才算「現存」
ZONE_RENAME = {'蜜源植物區': '植物與昆蟲區', '名人植物區': '植物名人園區'}

sys.path.insert(0, os.path.join(ROOT, 'tools'))


def say(s=''):
    print(s, flush=True)


# ---------- 準備輸入資料夾 ----------
if not os.path.isdir(IN):
    for sub in ('地圖', '照片'):
        os.makedirs(os.path.join(IN, sub), exist_ok=True)
    with open(os.path.join(IN, '說明.txt'), 'w', encoding='utf-8') as f:
        f.write(__doc__)
    say(f'已經建好 {IN}，把要更新的東西放進去再執行一次。')

os.makedirs(DATA, exist_ok=True)


def newest(pattern, fallback_dir, fallback_pattern):
    """先找更新資料夾，沒有就用上次存的基準檔。回傳 (檔案清單, 是不是新的)"""
    got = sorted(glob.glob(pattern))
    if got:
        return got, True
    return sorted(glob.glob(os.path.join(fallback_dir, fallback_pattern))), False


# ---------- 1. 主檔 ----------
xl, xl_new = newest(os.path.join(IN, '*.xlsx'), DATA, '主檔.xlsx')
if not xl:
    say('找不到主檔.xlsx。請從 Google 試算表下載（檔案 → 下載 → Microsoft Excel），')
    say(f'放到 {IN}/ 底下，再執行一次。')
    sys.exit(1)
from openpyxl import load_workbook                                    # noqa: E402


def is_master(p):
    """資料夾裡可能放了別的 xlsx（清單、報表⋯⋯），只有含『物種主檔』那一張的才算。"""
    try:
        w = load_workbook(p, read_only=True)
        try:
            return '物種主檔' in w.sheetnames
        finally:
            w.close()
    except Exception:
        return False


# 資料夾裡有好幾個 xlsx 時，用最近下載、而且真的是主檔的那一個（不要挑到上次的舊檔）
cand = [p for p in sorted(xl, key=os.path.getmtime, reverse=True) if is_master(p)]
if not cand:
    say('資料夾裡的 xlsx 都沒有「物種主檔」工作表，請確認下載的是對的檔案。')
    for p in sorted(xl, key=os.path.getmtime, reverse=True):
        say(f'　看過：{os.path.basename(p)}')
    sys.exit(1)
MASTER = cand[0]
say(f'主檔：{os.path.basename(MASTER)}' + ('　（新的）' if xl_new else '　（沿用上次）'))
if len(xl) - len(cand) > 0:
    say(f'　（資料夾裡另外有 {len(xl) - len(cand)} 個 xlsx 不是主檔，已經略過）')
elif len(xl) > 1:
    say('　（資料夾裡有 ' + str(len(xl)) + ' 個 xlsx，用了最新的這個；舊的建議刪掉）')

wb = load_workbook(MASTER, data_only=True)
if '物種主檔' not in wb.sheetnames:
    say('這個 xlsx 裡沒有「物種主檔」工作表，請確認下載的是對的檔案。'); sys.exit(1)

# ---------- 2. 名稱對照表 ----------
RULES_CSV = os.path.join(DATA, '名稱對照表.csv')
rules = {r['原名稱']: r for r in csv.DictReader(open(RULES_CSV, encoding='utf-8-sig'))}
# 主檔自己的「名稱對照表」分頁如果比較新，以它為準
if '名稱對照表' in wb.sheetnames:
    it = wb['名稱對照表'].iter_rows(values_only=True)
    hdr = list(next(it))
    if hdr and hdr[0] == '原名稱':
        got = {}
        for r in it:
            if r and r[0]:
                got[str(r[0]).strip()] = {'原名稱': str(r[0]).strip(),
                                          '處理方式': (r[1] or '').strip(),
                                          '併入': (r[2] or '').strip(),
                                          '原因': (r[3] or '').strip()}
        if len(got) > len(rules):
            rules = got
            with open(RULES_CSV, 'w', encoding='utf-8-sig', newline='') as f:
                w = csv.DictWriter(f, fieldnames=['原名稱', '處理方式', '併入', '原因'])
                w.writeheader(); w.writerows(rules.values())
            say(f'名稱對照表改用主檔裡的版本（{len(rules)} 條）')
say(f'名稱對照表：{len(rules)} 條')


def canon(n):
    seen = set()
    while n in rules and rules[n]['處理方式'] == '合併' and n not in seen:
        seen.add(n); n = rules[n]['併入']
    return n


# ---------- 2b. 收進標註工具產出的新記錄 ----------
OBS_CSV = os.path.join(DATA, '觀測記錄.csv')
OBS_COLS = ['花名', '日期', '區域', '檔名', '部位', '緯度', '經度']
obs_rows = list(csv.DictReader(open(OBS_CSV, encoding='utf-8-sig'))) if os.path.exists(OBS_CSV) else []
PHOTO_DIR = os.path.join(IN, '照片')
PENDING = os.path.join(IN, '待標註')
WAIT_DIR = os.path.join(IN, '待查名稱')          # 還沒查到花名的照片先放這裡
WAIT_CSV = os.path.join(IN, '待查名稱.csv')
waiting = {}
if os.path.exists(WAIT_CSV):
    for r in csv.DictReader(open(WAIT_CSV, encoding='utf-8-sig')):
        if r.get('檔名'):
            waiting[os.path.splitext(r['檔名'])[0]] = r
# 認「檔名＋拍攝日期」，不要只認檔名。
# iPhone 的編號會繞回去重用：IMG_9840 可能是四月的蔓綠絨，也可能是十月的普萊氏月桃。
# 以前只比檔名，後來那一張整筆被丟掉、照片留在「待標註」裡，而且不出聲。
# 鍵用「去掉副檔名的檔名（轉小寫）＋拍攝日期」：
# 標註工具記的是 IMG_9840.jpg，實際歸檔的可能是 IMG_9840.HEIC，指的是同一張。
def rkey(fn, d):
    return (os.path.splitext(fn or '')[0].lower(), d or '')


by_key = {rkey(r['檔名'], r['日期']): r for r in obs_rows}


def find_photo(fn, *dirs):
    """照檔名（不管副檔名大小寫）在這幾個資料夾裡找那張照片"""
    base = os.path.splitext(fn)[0].lower()
    for dd in dirs:
        if not dd or not os.path.isdir(dd):
            continue
        for f in os.listdir(dd):
            if os.path.splitext(f)[0].lower() == base:
                return os.path.join(dd, f)
    return None


def same_file(a, b):
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        return (hashlib.md5(open(a, 'rb').read(65536)).digest()
                == hashlib.md5(open(b, 'rb').read(65536)).digest())
    except Exception:
        return False


def file_photo(src, nm):
    """把照片歸到該花的資料夾，之後就跟自己補的照片一樣處理"""
    if not src or not os.path.exists(src):
        return
    dst = os.path.join(PHOTO_DIR, canon(nm))
    os.makedirs(dst, exist_ok=True)
    tgt = os.path.join(dst, os.path.basename(src))
    if os.path.abspath(src) == os.path.abspath(tgt):
        return
    # 相機的編號每一萬張繞回來一次，同一株花過幾年會再出現同一個檔名。
    # 真的是同一張就不用搬，不是的話在後面加日期，不要把舊的蓋掉。
    if os.path.exists(tgt):
        if same_file(src, tgt):
            os.remove(src); return
        stem, ext = os.path.splitext(os.path.basename(src))
        for k in range(1, 100):
            alt = os.path.join(dst, f'{stem}_{k}{ext}')
            if not os.path.exists(alt):
                tgt = alt; break
            if same_file(src, alt):
                os.remove(src); return
        say(f'　{os.path.basename(src)} 在「{canon(nm)}」已經有同名的舊照片，'
            f'這一張存成 {os.path.basename(tgt)}')
    try:
        shutil.move(src, tgt)
    except Exception as e:
        say(f'  ! 搬不動 {os.path.basename(src)}：{e}')


added = dup = 0
relabel, no_info = [], []
for jf in sorted(glob.glob(os.path.join(IN, '新增記錄*.json'))):
    try:
        got = json.load(open(jf, encoding='utf-8'))
    except Exception as e:
        say(f'  ! 讀不了 {os.path.basename(jf)}：{e}'); continue
    for r in got.get('records', []):
        nm, d, z, fn = r.get('n', '').strip(), r.get('d', ''), r.get('z', '').strip(), r.get('f', '')
        part = (r.get('t') or '花').strip() or '花'
        if not nm or not d:
            no_info.append((fn or '（沒有檔名）', nm or '（沒打花名）', d or '（沒有日期）'))
            continue
        old = by_key.get(rkey(fn, d))
        if old is not None:
            if old['花名'] == nm and (old.get('部位') or '花') == part:
                dup += 1                      # 同一張照片重複匯出，跳過就好
                continue
            # 同一張照片改了花名或部位＝你重新標註過，以最新這一次為準
            was = old['花名']
            relabel.append((fn, was, old.get('部位') or '花', nm, part))
            old.update({'花名': nm, '區域': z or old.get('區域', ''), '部位': part})
            if was != nm:
                file_photo(find_photo(fn, PENDING, WAIT_DIR, os.path.join(PHOTO_DIR, canon(was))), nm)
            waiting.pop(os.path.splitext(fn)[0], None)
            continue
        row = {'花名': nm, '日期': d, '區域': z, '檔名': fn, '部位': part,
               '緯度': r.get('lat', ''), '經度': r.get('lon', '')}
        obs_rows.append(row); by_key[rkey(fn, d)] = row; added += 1
        file_photo(find_photo(fn, PENDING, WAIT_DIR), nm)
        waiting.pop(os.path.splitext(fn)[0], None)
    # 還沒查到名字的：收進「待查名稱」，不留在待標註裡礙事，也不會被忘記。
    # 下次跑 label.py 它們會一起出現，查到了直接標上去就好。
    for r in got.get('pending', []):
        fn, d = r.get('f', ''), r.get('d', '')
        if not fn:
            continue
        src = find_photo(fn, PENDING, WAIT_DIR)
        if src:
            os.makedirs(WAIT_DIR, exist_ok=True)
            tgt = os.path.join(WAIT_DIR, os.path.basename(src))
            if os.path.abspath(src) != os.path.abspath(tgt):
                try:
                    shutil.move(src, tgt)
                except Exception as e:
                    say(f'  ! 搬不動 {os.path.basename(src)}：{e}')
        waiting[os.path.splitext(fn)[0]] = {
            '檔名': fn, '拍攝日期': d, '可能的區域': r.get('z', ''),
            '緯度': r.get('lat', ''), '經度': r.get('lon', '')}
    os.makedirs(os.path.join(DATA, '已匯入'), exist_ok=True)
    shutil.move(jf, os.path.join(DATA, '已匯入',
                datetime.datetime.now().strftime('%Y%m%d_%H%M%S_') + os.path.basename(jf)))
if relabel:
    say(f'重新標註 {len(relabel)} 筆（以最新的為準）：')
    for fn, a, pa, b, pb in relabel[:20]:
        say(f'　{fn}　{a}（{pa}）→ {b}（{pb}）')
if no_info:
    say(f'　! 這 {len(no_info)} 筆沒有花名或日期，沒收進來，照片留在「待標註」：')
    for fn, nm, d in no_info[:20]:
        say(f'　  {fn}　花名 {nm}　日期 {d}')
if dup:
    say(f'　（{dup} 筆是同一張照片重複匯出，跳過）')

# ---------- 2c. 整種花改名 ----------
# 放一份「改花名.csv」（兩欄：原花名、改成）到 花曆更新/，
# 觀測記錄裡那一種花的每一筆都會改掉，照片資料夾也跟著搬。
# 主檔裡的花名要自己在 Google 試算表改，這裡改的是觀測記錄這一側。
RENAME_CSV = os.path.join(IN, '改花名.csv')
renamed = 0
if os.path.exists(RENAME_CSV):
    ren = {}
    for r in csv.DictReader(open(RENAME_CSV, encoding='utf-8-sig')):
        a = (r.get('原花名') or '').strip()
        b = (r.get('改成') or '').strip()
        if a and b and a != b:
            ren[a] = b
    for row in obs_rows:
        if row['花名'] in ren:
            row['花名'] = ren[row['花名']]; renamed += 1
    for a, b in ren.items():
        src = os.path.join(PHOTO_DIR, a)
        if os.path.isdir(src):
            for f in sorted(os.listdir(src)):
                if not f.startswith('.'):
                    file_photo(os.path.join(src, f), b)
            try:
                os.rmdir(src)
            except OSError:
                pass
    if ren:
        say(f'改花名 {len(ren)} 種、觀測記錄 {renamed} 筆：')
        for a, b in list(ren.items())[:20]:
            say(f'　{a} → {b}')
        say('　（主檔那邊的花名記得自己在 Google 試算表一起改）')
        os.makedirs(os.path.join(DATA, '已匯入'), exist_ok=True)
        shutil.move(RENAME_CSV, os.path.join(DATA, '已匯入',
                    datetime.datetime.now().strftime('%Y%m%d_%H%M%S_改花名.csv')))

# 待查名稱的清單：有人查到名字就會自動從這裡消失
WCOLS = ['檔名', '拍攝日期', '可能的區域', '緯度', '經度']
if waiting:
    with open(WAIT_CSV, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=WCOLS, extrasaction='ignore')
        w.writeheader()
        for k in sorted(waiting):
            w.writerow(waiting[k])
    say(f'還沒查到花名的 {len(waiting)} 張，照片收在「待查名稱/」，清單寫到 待查名稱.csv')
    say('　（下次跑 label.py 它們會一起出現，查到名字直接標上去就好）')
elif os.path.exists(WAIT_CSV):
    os.remove(WAIT_CSV)
if added or relabel or renamed:
    with open(OBS_CSV, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=OBS_COLS); w.writeheader(); w.writerows(obs_rows)
    if added:
        say(f'新記錄 {added} 筆已收進觀測記錄')
if obs_rows:
    nf = sum(1 for r in obs_rows if (r.get('部位') or '花') != '花')
    say(f'觀測記錄累計 {len(obs_rows)} 筆' + (f'（其中 {nf} 筆非花，不算開花月份）' if nf else ''))
    # 給 build_photos.py 看的小抄：這些檔名不是花，挑照片時不要優先
    os.makedirs(PHOTO_DIR, exist_ok=True)
    # 鍵是「花名/檔名」：副檔名去掉（標註工具記的是 .jpg，歸檔的可能還是 .HEIC），
    # 前面加花名是因為檔名會重複——IMG_9840 這一張是別種花的植株照，
    # 不加花名就會把另一種花的開花照也當成非花照，害它當不成代表照。
    json.dump({canon(r['花名']) + '/' + os.path.splitext(r['檔名'])[0].lower(): r['部位']
               for r in obs_rows if r.get('檔名') and (r.get('部位') or '花') != '花'},
              open(os.path.join(PHOTO_DIR, '.部位.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=0)
    # 跑完還留在「待標註」的，就是這一輪沒收進來的，講清楚免得你以為都進去了
    left = [f for f in sorted(os.listdir(PENDING))
            if not f.startswith('.')] if os.path.isdir(PENDING) else []
    if left:
        say(f'　「待標註」還留著 {len(left)} 個檔案（沒有對應的新記錄）：'
            + '、'.join(left[:12]) + ('…' if len(left) > 12 else ''))

# 整理成「花名 -> 月份、筆數、最後拍到、區域」
obs = {}
for r in obs_rows:
    cn = canon(r['花名'].strip())
    d = r['日期'].strip()
    if len(d) < 7:
        continue
    o = obs.setdefault(cn, {'months': set(), 'n': 0, 'last': '', 'zone': '',
                            'll': None, 'parts': set()})
    part = (r.get('部位') or '花').strip() or '花'
    o['parts'].add(part)
    # 只有「花」才算開花月份與記錄數；植株、果、葉只是照片
    if part == '花':
        o['months'].add(int(d[5:7])); o['n'] += 1
    o['last'] = max(o['last'], d)
    if r['區域'].strip():
        o['zone'] = ZONE_RENAME.get(r['區域'].strip(), r['區域'].strip())
    try:
        if r.get('緯度') and r.get('經度'):
            o['ll'] = (float(r['緯度']), float(r['經度']))
    except (TypeError, ValueError):
        pass

# 「記錄部位」欄的意思是「除了花，還拍到什麼」。植株、其他只是照片屬性，不寫進這一欄，
# 不然一朵拍過花的花會變成只寫「植株」，看起來像沒拍到花。
PART_IN_MASTER = {'果', '葉'}

EXCL = {n for n, r in rules.items() if r['處理方式'] == '不收錄'}
MAPX = {n for n, r in rules.items() if r['處理方式'] in ('地圖不收錄', '地圖不放')}
json.dump({n: canon(n) for n, r in rules.items() if r['處理方式'] == '合併'},
          open(os.path.join(ROOT, 'tools/aliases.json'), 'w'), ensure_ascii=False, indent=0)

# ---------- 3. 地圖 KML ----------
kmls, kml_new = newest(os.path.join(IN, '地圖/*.km[lz]'), os.path.join(DATA, 'kml'), '*.kml')
# My Maps 預設下載的是 .kmz（壓縮過的 kml），這裡自動解開
if any(f.lower().endswith('.kmz') for f in kmls):
    import zipfile, tempfile
    tmp = tempfile.mkdtemp()
    out = []
    for f in kmls:
        if not f.lower().endswith('.kmz'):
            out.append(f); continue
        try:
            z = zipfile.ZipFile(f)
            inner = next(i for i in z.namelist() if i.lower().endswith('.kml'))
            dst = os.path.join(tmp, os.path.splitext(os.path.basename(f))[0] + '.kml')
            with open(dst, 'wb') as fh:
                fh.write(z.read(inner))
            out.append(dst)
            say(f'　解開 {os.path.basename(f)}（kmz）')
        except Exception as e:
            say(f'  ! 解不開 {os.path.basename(f)}：{e}')
    kmls = out
# 同一份地圖存成兩個檔名（下載兩次）的話只讀一次，不然每一株會變成兩株
import hashlib                                                        # noqa: E402
_seen, _uniq, _dup = set(), [], []
for f in kmls:
    h = hashlib.md5(open(f, 'rb').read()).hexdigest()
    (_uniq if h not in _seen else _dup).append(f); _seen.add(h)
if _dup:
    say('　同樣內容的 KML 有好幾份，只讀一份：跳過 '
        + '、'.join(os.path.basename(f) for f in _dup))
kmls = _uniq
say(f'地圖 KML：{len(kmls)} 個檔' + ('　（新的）' if kml_new else '　（沿用上次）'))

NS = '{http://www.opengis.net/kml/2.2}'
pins = collections.defaultdict(list)       # 內部代號 -> [(lat, lon)]
loose = []                                 # 沒有編號的圖釘 [(名稱, lat, lon)]
for f in kmls:
    try:
        root = ET.parse(f).getroot()
    except Exception as e:
        say(f'  ! 讀不了 {os.path.basename(f)}：{e}'); continue
    for p in root.iter(NS + 'Placemark'):
        nm = (p.findtext(NS + 'name') or '').strip()
        m = re.match(r'(\S+?-\d+)', nm)
        c = p.find('.//' + NS + 'coordinates')
        if c is None or not c.text:
            continue
        try:
            lo, la = c.text.strip().split(',')[:2]
            la, lo = float(la), float(lo)
        except Exception:
            continue
        if m:
            pins[m.group(1)].append((la, lo))
        elif nm and p.find('.//' + NS + 'Point') is not None:
            loose.append((nm, la, lo))      # 線和面（步道、道路、區域範圍）不算
say(f'　讀到 {sum(len(v) for v in pins.values())} 個點、{len(pins)} 個代號'
    + (f'，另外有 {len(loose)} 個沒編號的點' if loose else ''))

# 保險：新匯出的 KML 如果點數明顯變少，多半是只匯出了一個圖層
BASE_KML = os.path.join(DATA, 'kml')
if kml_new:
    prev = 0
    done = set()
    for f in sorted(glob.glob(os.path.join(BASE_KML, '*.kml'))):
        try:
            h = hashlib.md5(open(f, 'rb').read()).hexdigest()
            if h in done:
                continue
            done.add(h)
            # 跟 now 一樣只數「有編號的圖釘」，不要把步道、區域範圍也算進去
            for p in ET.parse(f).getroot().iter(NS + 'Placemark'):
                c = p.find('.//' + NS + 'coordinates')
                if c is not None and c.text and \
                        re.match(r'(\S+?-\d+)', (p.findtext(NS + 'name') or '').strip()):
                    prev += 1
        except Exception:
            pass
    now = sum(len(v) for v in pins.values())
    if prev and now < prev * 0.8 and '--force' not in sys.argv:
        say(f'  ! 新的 KML 只有 {now} 個點，上次有 {prev} 個，少了超過兩成。')
        say('    My Maps 匯出時要選「整張地圖」而不是單一圖層。')
        say('    已經停下來，沒有改動任何資料。確定要用的話在指令後面加 --force。')
        sys.exit(2)

# ---------- 3b. 沒有編號的圖釘：同一種花的另一個位置 ----------
# 在 My Maps 直接加一個點、名稱打花名就好，這裡會自動配一個內部代號，
# 並且把代號記在 tools/data/圖釘編號.csv，之後每次都認得同一個點。
PIN_CSV = os.path.join(DATA, '圖釘編號.csv')
PIN_COLS = ['內部代號', '中文名', '緯度', '經度', '區域', '備註']
remembered = list(csv.DictReader(open(PIN_CSV, encoding='utf-8-sig'))) \
    if os.path.exists(PIN_CSV) else []
extra_rows = []


def metres(a, b):
    import math
    dy = (a[0] - b[0]) * 111320
    dx = (a[1] - b[1]) * 111320 * math.cos(math.radians(a[0]))
    return (dx * dx + dy * dy) ** .5


if loose:
    # 先從主檔讀出：代號 -> (中文名, 區域)，以及每一區慣用的代號前綴與目前最大號
    m_name, m_zone, zpre, pmax = {}, {}, {}, collections.Counter()
    by_name = {}
    it0 = wb['物種主檔'].iter_rows(values_only=True)
    h0 = [str(x).strip() if x else '' for x in next(it0)]
    c0 = {k: i for i, k in enumerate(h0)}
    all_names = set()
    for r0 in it0:
        if not r0 or not r0[c0['內部代號']]:
            continue
        cd = str(r0[c0['內部代號']]).strip()
        nm0 = str(r0[c0['中文名']] or '').strip()
        z0 = str(r0[c0['區域']] or '').strip()
        z0 = ZONE_RENAME.get(z0, z0)
        m_name[cd] = nm0; m_zone[cd] = z0; all_names.add(canon(nm0))
        by_name.setdefault(canon(nm0), []).append(cd)
        mm = re.match(r'(.+)-(\d+)$', cd)
        if mm:
            pre, num = mm.group(1), int(mm.group(2))
            pmax[pre] = max(pmax[pre], num)
            if z0:
                zpre.setdefault(z0, collections.Counter())[pre] += 1
    # 已經配過號的也要算進最大號，免得撞號
    for r0 in remembered:
        mm = re.match(r'(.+)-(\d+)$', r0['內部代號'])
        if mm:
            pmax[mm.group(1)] = max(pmax[mm.group(1)], int(mm.group(2)))

    ref = [(la, lo, m_zone[cd]) for cd, qs in pins.items() if m_zone.get(cd)
           for la, lo in qs]

    def zone_at(la, lo, k=9):
        if not ref:
            return ''
        near = sorted(ref, key=lambda r: metres((la, lo), (r[0], r[1])))[:k]
        return collections.Counter(r[2] for r in near).most_common(1)[0][0]

    say()
    for nm0, la, lo in loose:
        cn0 = canon(re.sub(r'^[\W_]+', '', nm0).strip())
        brand_new = cn0 not in all_names      # 主檔連這個花名都還沒有
        hit = None
        for r0 in remembered:
            if r0['中文名'] == cn0 and \
                    metres((la, lo), (float(r0['緯度']), float(r0['經度']))) < 60:
                hit = r0; break
        z0 = zone_at(la, lo)
        # 主檔有這個代號、但地圖上一直沒有點 —— 這一針就是補給它的
        empty = [] if brand_new else [c for c in by_name.get(cn0, []) if c not in pins]
        if hit:
            hit['緯度'], hit['經度'] = f'{la:.7f}', f'{lo:.7f}'   # 記住新位置
            code = hit['內部代號']
        elif empty:
            code = next((c for c in empty if m_zone.get(c) == z0), empty[0])
            remembered.append({'內部代號': code, '中文名': cn0, '區域': m_zone.get(code, z0),
                               '緯度': f'{la:.7f}', '經度': f'{lo:.7f}', '備註': ''})
            say(f'  沒編號的點「{cn0}」補上主檔既有的代號 {code}'
                f'（{m_zone.get(code) or "沒寫區域"}）')
        else:
            pre = (zpre.get(z0).most_common(1)[0][0] if zpre.get(z0) else '新')
            pmax[pre] += 1
            code = f'{pre}-{pmax[pre]:02d}'
            note = ('地圖上新加的花，主檔還沒有這一種；月份與記錄數留空'
                    if brand_new else '同一種花的另一個位置；月份與記錄數留空')
            remembered.append({'內部代號': code, '中文名': cn0, '區域': z0,
                               '緯度': f'{la:.7f}', '經度': f'{lo:.7f}', '備註': note})
            say(f'  沒編號的點「{cn0}」配到新代號 {code}（{z0 or "區域判斷不出來"}）'
                + ('　← 主檔還沒有這一種花' if brand_new else ''))
        pins[code].append((la, lo))
    with open(PIN_CSV, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=PIN_COLS, extrasaction='ignore')
        w.writeheader(); w.writerows(remembered)
    # 待貼清單每次重算：主檔還沒有這個代號的，就一直列著，直到貼進去為止
    extra_rows = [{'內部代號': r['內部代號'], '中文名': r['中文名'],
                   '區域': r.get('區域') or '',
                   '備註': r.get('備註') or '地圖上的點，主檔還沒有這一列'}
                  for r in remembered if r['內部代號'] not in m_name]
    if extra_rows:
        say(f'　主檔還沒有的代號 {len(extra_rows)} 個，會寫進「新增物種_待貼到主檔.csv」')
    say(f'　圖釘編號表：{len(remembered)} 筆（{PIN_CSV}）')

# ---------- 4. 溫室 / 蘭房 ----------
# 不用算了：溫室／蘭房／多肉溫室看主檔的「室內」欄，
# 跟 make_map.py 同一個來源。（以前是拿 map.osm 的建物多邊形套疊，會誤判）

# ---------- 5. 印刷編號 ----------
pnum = {}
PN = os.path.join(DATA, '印刷編號.csv')
if os.path.exists(PN):
    for r in csv.DictReader(open(PN, encoding='utf-8-sig')):
        if r.get('印刷編號'):
            pnum[r['內部代號']] = r['印刷編號'].split('、')

# ---------- 6. 組出物種資料 ----------
rows = []
it = wb['物種主檔'].iter_rows(values_only=True)
hdr = [str(x).strip() if x else '' for x in next(it)]
col = {h: i for i, h in enumerate(hdr)}


def g(r, name, default=''):
    i = col.get(name)
    return default if i is None or i >= len(r) or r[i] is None else r[i]


need = ['內部代號', '中文名', '狀態修正', '自動開花月份', '月份修正', '最後拍到',
        '拍到年份', '記錄數', '區域', '記錄部位']
missing = [n for n in need if n not in col]
if missing:
    say('主檔少了這些欄位：' + '、'.join(missing)); sys.exit(1)
NOTE_COL = '說明' if '說明' in col else ('備註' if '備註' in col else None)
if NOTE_COL:
    say(f'花的說明文字取自「{NOTE_COL}」欄')

for r in it:
    if not r or not g(r, '內部代號'):
        continue
    z = str(g(r, '區域')).strip()
    rows.append(dict(id=str(g(r, '內部代號')).strip(), n=str(g(r, '中文名')).strip(),
                     fix=str(g(r, '狀態修正')).strip(), months=g(r, '自動開花月份'),
                     mfix=str(g(r, '月份修正')).strip(), last=g(r, '最後拍到'),
                     years=g(r, '拍到年份'), c=g(r, '記錄數', 0) or 0,
                     zone=ZONE_RENAME.get(z, z), parts=g(r, '記錄部位'),
                     up=str(g(r, '上地圖')).strip() != '否',
                     inn=str(g(r, '室內')).strip() if '室內' in col else '',
                     note=str(g(r, NOTE_COL)).strip() if NOTE_COL else ''))
n_off = sum(1 for r in rows if not r['up'])
say(f'主檔 {len(rows)} 列' + (f'，其中 {n_off} 列「上地圖」是否，不給地圖編號' if n_off else ''))

groups = collections.defaultdict(list)
for r in rows:
    groups[canon(r['n'])].append(r)

out, dropped = [], []
for cn, g in groups.items():
    if cn in EXCL:
        dropped.append((cn, '名稱對照表 不收錄')); continue
    # 標成「不收錄」的是那一列，不是整種花。同名的其他列還在就留著。
    g = [r for r in g if r['fix'] != '不收錄']
    if not g:
        dropped.append((cn, '主檔 不收錄')); continue
    fixes = [r['fix'] for r in g if r['fix']]
    # 代表列：同名的好幾列裡，用記錄數最多的那一列（它的區域最可信）
    same = [r for r in g if r['n'] == cn] or g
    rep = max(same, key=lambda r: (r['c'], r['last'] or ''))
    months, years, parts, nos, ind = set(), set(), set(), [], set()
    cnt, last = 0, ''
    for r in g:
        src = r['mfix'] or r['months']
        months |= {int(x) for x in str(src).replace('，', ',').split(',') if x.strip().isdigit()}
        years |= {int(x) for x in str(r['years']).split() if x.strip().isdigit()}
        cnt += r['c']; last = max(last, r['last'] or '')
        if r['parts']:
            parts |= set(str(r['parts']).split('、'))
        if r['up']:
            nos += pnum.get(r['id'], [])
        # 室內（溫室／蘭房／多肉溫室）一律看主檔那一欄。
        # 以前是拿地圖的點去跟 OSM 的建物多邊形做套疊，結果有的花在屋簷邊緣被誤判，
        # 多肉溫室更是整個認不出來，網站和紙本地圖因此對不起來。
        ind |= {x.strip() for x in re.split(r'[、,，]', r.get('inn') or '') if x.strip()}
        if r['id'] in pins:
            pass
    o = obs.get(cn)
    if o:
        months |= o['months']
        parts |= o['parts'] & PART_IN_MASTER
        cnt += o['n']
        last = max(str(last), o['last'])
        years |= {int(o['last'][:4])}
    has_pin = any(r['id'] in pins for r in g)
    # 同一種花有好幾列時，只要還有一列是「現存」，整種就算現存——
    # 不能因為其中一株標了「近年未見」就把整種拉下來，那會害它的地圖編號查不到
    auto = '現存' if (str(last) >= CUTOFF or has_pin) else '近年未見'
    RANK = {'現存': 3, '近年未見': 2, '已不在': 1}
    st = max([r['fix'] or auto for r in g] or [auto], key=lambda x: RANK.get(x, 0))
    onmap = st == '現存' and cn not in MAPX

    def key(x):
        try:
            return tuple(int(v) for v in x.split('-'))
        except Exception:
            return (9, 9999)
    note = next((r['note'] for r in g if r.get('note')), '')
    rec = dict(id=rep['id'], n=cn, m=sum(1 << (k - 1) for k in months),
               y=sum(1 << (k - 2023) for k in years if 2023 <= k <= 2026),
               c=cnt, last=str(last), st=st,
               no=sorted(set(nos), key=key) if onmap else [],
               z=rep['zone'], p='、'.join(sorted(parts)), i='、'.join(sorted(ind)))
    others = sorted({r['zone'] for r in g if r['zone'] and r['zone'] != rep['zone']})
    if others:
        rec['zz'] = others
    if note:
        rec['t'] = note
    out.append(rec)
# ---------- 6b. 觀測記錄裡出現、主檔還沒有的花 ----------
# 每一區的代號前綴與目前最大號，用來配新代號
zone_prefix, prefix_max = {}, collections.Counter()
for r in rows:
    m = re.match(r'(.+)-(\d+)$', r['id'])
    if not m:
        continue
    pre, num = m.group(1), int(m.group(2))
    prefix_max[pre] = max(prefix_max[pre], num)
    if r['zone']:
        zone_prefix.setdefault(r['zone'], collections.Counter())[pre] += 1

for r0 in remembered:                      # 3b 已經配掉的號不要再用
    mm = re.match(r'(.+)-(\d+)$', r0['內部代號'])
    if mm:
        prefix_max[mm.group(1)] = max(prefix_max[mm.group(1)], int(mm.group(2)))

# 主檔標了「不收錄」而被拿掉的花，不要又從觀測記錄裡冒出來
gone_excl = {cn for cn, why in dropped if '不收錄' in why}
have = {x['n'] for x in out}
fresh = []
for cn, o in sorted(obs.items()):
    if cn in have or cn in EXCL or cn in gone_excl:
        continue
    z = o['zone']
    pre = (zone_prefix.get(z).most_common(1)[0][0] if zone_prefix.get(z) else '新')
    prefix_max[pre] += 1
    code = f'{pre}-{prefix_max[pre]:02d}'
    yr = int(o['last'][:4])
    out.append(dict(id=code, n=cn, m=sum(1 << (k - 1) for k in o['months']),
                    y=sum(1 << (k - 2023) for k in [yr] if 2023 <= k <= 2026),
                    c=o['n'], last=o['last'], st='現存', no=[], z=z,
                    p='、'.join(sorted(o['parts'] & PART_IN_MASTER)), i=''))
    fresh.append({'內部代號': code, '中文名': cn, '區域': z,
                  '備註': ('新的花；開花月份與記錄數由觀測記錄自動帶入，這兩欄請留空'
                           if o['months'] else
                           '新的花；目前只有植株／果葉照，還沒拍到花，開花月份先留空'),
                  '_月份': ','.join(str(x) for x in sorted(o['months'])) or '（還沒拍到花）'})
    have.add(cn)

if fresh or extra_rows:
    say()
if fresh:
    say(f'觀測記錄帶出 {len(fresh)} 種主檔還沒有的花：')
    for f2 in fresh:
        mm = f2['_月份']
        say(f"　{f2['內部代號']}　{f2['中文名']}　{f2['區域']}　" + (mm if mm.startswith('（') else mm + ' 月'))

if fresh or extra_rows:
    nf = os.path.join(IN, '新增物種_待貼到主檔.csv')
    with open(nf, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=['內部代號', '中文名', '區域', '備註'],
                           extrasaction='ignore')
        w.writeheader(); w.writerows(fresh + extra_rows)
    say(f'清單寫到 {nf}（{len(fresh)} 種新的花、{len(extra_rows)} 個新位置），'
        '可以貼進 Google 試算表的物種主檔')
    say('　（只貼代號、中文名、區域三欄，月份和記錄數留空，那兩欄會自動算）')
else:
    old_nf = os.path.join(IN, '新增物種_待貼到主檔.csv')
    if os.path.exists(old_nf):
        os.remove(old_nf)          # 上次的已經貼過了，刪掉免得又貼一次

if fresh:
    # 待定位 KML：先放在該區中心，匯入 My Maps 之後把點拖到正確位置
    zf = os.path.join(ROOT, 'src/zones', SLUG + '.json')
    centres = json.load(open(zf, encoding='utf-8')) if os.path.exists(zf) else {}
    pts, n_gps = [], 0
    for f2 in fresh:
        ll = obs.get(f2['中文名'], {}).get('ll')
        if ll:
            pts.append((f2, ll, True)); n_gps += 1
        elif f2['區域'] in centres:
            pts.append((f2, centres[f2['區域']], False))
    if pts:
        kf = os.path.join(IN, '待定位.kml')
        with open(kf, 'w', encoding='utf-8') as fh:
            fh.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                     '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
                     '<name>新增的花（' + str(len(pts)) + ' 點）</name>'
                     '<description>標「GPS」的是照片本身的座標，通常不用調；'
                     '標「概略」的只是該區中心，要拖到實際位置。名稱不要改。</description>')
            for f2, ll, exact in pts:
                tag = 'GPS' if exact else '概略'
                fh.write(f"<Placemark><name>{f2['內部代號']} {f2['中文名']}</name>"
                         f"<description>{tag}</description>"
                         f"<Point><coordinates>{ll[1]:.7f},{ll[0]:.7f},0</coordinates></Point></Placemark>")
            fh.write('</Document></kml>')
        say(f'{kf} 可以匯入 My Maps：{n_gps} 點用照片的 GPS 座標'
            + (f'、{len(pts)-n_gps} 點只是該區中心要自己拖' if len(pts) - n_gps else ''))
    miss = [f2['中文名'] for f2 in fresh if f2['區域'] not in centres]
    if miss:
        say(f'　（{"、".join(miss)} 的區域沒有中心座標，要自己在 My Maps 加點）')

# ---------- 6c. 主檔有、地圖上還沒有點的 ----------
st_of = {x['n']: x['st'] for x in out}
gap = [r for r in rows
       if r['up'] and r['id'] not in pins and st_of.get(canon(r['n'])) == '現存']
gf = os.path.join(IN, '地圖缺點.csv')
if gap:
    with open(gf, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=['內部代號', '中文名', '區域', '最後拍到'])
        w.writeheader()
        for r in sorted(gap, key=lambda r: (r['zone'], r['id'])):
            w.writerow({'內部代號': r['id'], '中文名': r['n'],
                        '區域': r['zone'], '最後拍到': str(r['last'] or '')})
    say()
    say(f'主檔有、地圖上還沒有點的：{len(gap)} 株，清單寫到 {gf}')
    say('　（在 My Maps 加一個點、名稱打花名就好，代號會自動接上）')
elif os.path.exists(gf):
    os.remove(gf)

out.sort(key=lambda x: x['n'])

# 跟上次比對
SP = os.path.join(ROOT, 'src/data', SLUG + '.json')
old = {x['n']: x for x in json.load(open(SP, encoding='utf-8'))} if os.path.exists(SP) else {}
new = {x['n']: x for x in out}
gone = sorted(set(old) - set(new)); add = sorted(set(new) - set(old))
chg = [(n, old[n]['st'], new[n]['st']) for n in new if n in old and old[n]['st'] != new[n]['st']]

json.dump(out, open(SP, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))

# ---------- 6c. 舊網址導向 ----------
# 網頁網址從「內部代號」改成「花名」之後，所有舊網址都要 301 導過去，
# 不然 Google 和別人存的連結會變 404。
#
# 代號本來就會換人：同一種花在主檔有好幾列時，網頁用的是記錄數最多那一列的代號，
# 你補一張照片就可能換成另一列。所以這份對照表是「累積」的——
# 代號進去就不再拿掉，就算你之後把那一列從主檔刪了，舊網址還是導得到。
HIST = os.path.join(DATA, '舊網址.csv')
hist = {}
if os.path.exists(HIST):
    for r in csv.DictReader(open(HIST, encoding='utf-8-sig')):
        if r.get('內部代號') and r.get('花名'):
            hist[r['內部代號']] = r['花名']

for r in rows:                       # 主檔每一列的代號，都可能曾經是網址
    hist[r['id']] = canon(r['n'])
for x in out:                        # 這一輪真正用到的代號（含觀測記錄新配的）
    hist[x['id']] = x['n']

alive = {x['n'] for x in out}
hist = {c: n for c, n in hist.items() if n in alive}   # 花整個沒了就讓它 404，不亂導

with open(HIST, 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f); w.writerow(['內部代號', '花名'])
    for c in sorted(hist):
        w.writerow([c, hist[c]])

RD = os.path.join(ROOT, 'public', '_redirects')
# 路徑一定要寫成編碼後的樣子（竹-29 → %E7%AB%B9-29）。
# Cloudflare 是拿瀏覽器送來的原始路徑去比對的，寫中文原字對不上，驗證過。
enc = lambda s: urllib.parse.quote(s, safe='')
lines = ['# 這個檔是 tools/update.py 產的，不要手改。',
         '# 舊的「內部代號」網址 301 導到現在的「花名」網址。']
for c in sorted(hist):
    lines.append(f'/{SLUG}/flower/{enc(c)}/  /{SLUG}/flower/{enc(hist[c])}/  301')
os.makedirs(os.path.dirname(RD), exist_ok=True)
open(RD, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
say()
say(f'舊網址導向 {len(hist)} 條，寫到 public/_redirects')
if len(hist) > 1900:
    say('　⚠️ Cloudflare 的上限是 2000 條，快滿了，跟我說一聲要換做法。')

cnt_st = collections.Counter(x['st'] for x in out)
say()
say(f'物種 {len(out)} 種　{dict(cnt_st)}　排除 {len(dropped)} 種')
if add:
    say(f'新增 {len(add)} 種：' + '、'.join(add[:30]) + ('…' if len(add) > 30 else ''))
if gone:
    say(f'移除 {len(gone)} 種：' + '、'.join(gone[:30]) + ('…' if len(gone) > 30 else ''))
if chg:
    say(f'狀態改變 {len(chg)} 種：' + '、'.join(f'{n} {a}→{b}' for n, a, b in chg[:20]))
if not (add or gone or chg):
    say('物種資料沒有變動')

# ---------- 7. 把這次用的輸入存成下次的基準 ----------
if xl_new:
    shutil.copy2(MASTER, os.path.join(DATA, '主檔.xlsx'))
if kml_new:
    kd = os.path.join(DATA, 'kml')
    shutil.rmtree(kd, ignore_errors=True); os.makedirs(kd)
    for f in kmls:
        shutil.copy2(f, kd)

# ---------- 8. 照片 ----------
CFG = os.path.join(DATA, 'config.json')
cfg = json.load(open(CFG, encoding='utf-8')) if os.path.exists(CFG) else {}
fb = None
for cand in [os.path.join(IN, 'FB匯出'), cfg.get('fb', '')]:
    if cand and os.path.isdir(os.path.join(cand, 'posts', 'album')):
        fb = cand; break
    if cand and os.path.isdir(cand):
        sub = glob.glob(os.path.join(cand, '*', 'posts', 'album'))
        if sub:
            fb = os.path.dirname(os.path.dirname(sub[0])); break
if fb:
    cfg['fb'] = fb
    json.dump(cfg, open(CFG, 'w', encoding='utf-8'), ensure_ascii=False)

say()
photo_dir = os.path.join(IN, '照片')
legacy = os.path.expanduser('~/Documents/花曆照片補充')
if not os.path.isdir(photo_dir) and os.path.isdir(legacy):
    photo_dir = legacy
if fb or os.path.isdir(photo_dir):
    say('開始處理照片…')
    t0 = time.time()
    rc = subprocess.run([sys.executable, os.path.join(ROOT, 'tools/build_photos.py'),
                         fb or '', photo_dir]).returncode
    if rc != 0:
        say('照片處理沒有完成，上面應該有錯誤訊息。')
    else:
        say(f'照片處理完成（{time.time()-t0:.0f} 秒）')
else:
    say('沒有找到 FB 匯出資料夾，也沒有補充照片，照片維持原樣。')

say()
say('全部完成。接著執行：')
say('  npm run build && git add -A && git commit -m "更新" && git push')
