#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
小花老師的花曆 — 照片處理

用法（在 smallflower-web 資料夾裡執行）：
    python3 tools/build_photos.py "/Users/chenqingyu/Downloads/this_profile's_activity_across_facebook 2"

做三件事：
  1. 掃描 FB 匯出的所有照片，用圖說對到花名
  2. 自動評分挑出每種花最好的 4 張，做成網站用的圖，寫到 public/p/
  3. 另外做一份「挑片工具」到 ~/Documents/花曆挑片/，可以自己換照片

如果 tools/photo_picks.json 存在（挑片工具匯出的檔案），那些花會照你挑的來，
其餘的才用自動評分。
"""
import os, sys, json, glob, hashlib, datetime, shutil, re, time

try:
    from PIL import Image, ImageOps, ImageFilter, ImageStat
    try:
        import pillow_heif                      # 選用：讓 iPhone 的 .HEIC 也能讀
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
except ImportError:
    print("""
少了 Pillow 這個套件。請先執行下面這行安裝，再重跑一次：

    pip3 install --user pillow

如果出現 externally-managed-environment 的錯誤，改用：

    pip3 install --user --break-system-packages pillow
""")
    sys.exit(1)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLUG = 'tpbg'
N_PICK = 4
PICKER = os.path.expanduser('~/Documents/花曆挑片')
EXTRA = os.path.expanduser('~/Documents/花曆更新/照片')
EXTS = ('.jpg', '.jpeg', '.png', '.heic', '.heif', '.tif', '.tiff', '.webp')

FB = sys.argv[1].rstrip('/') if len(sys.argv) > 1 else ''
if len(sys.argv) > 2 and sys.argv[2]:
    EXTRA = sys.argv[2].rstrip('/')
if FB and not os.path.isdir(os.path.join(FB, 'posts', 'album')):
    print(f'找不到 {FB}/posts/album，當作沒有 FB 匯出繼續。')
    FB = ''
if not FB and not os.path.isdir(EXTRA):
    print('既沒有 FB 匯出也沒有補充照片，沒事可做。'); sys.exit(0)


def fix(s):
    if not isinstance(s, str):
        return s
    try:
        return s.encode('latin-1').decode('utf-8')
    except Exception:
        return s


def head_name(desc):
    if not desc:
        return None
    d = desc.strip().replace('　', ' ')
    h = re.split(r'[：:，,\n]', d)[0].strip()
    h = re.sub(r'[（(].*?[)）]', '', h).strip()
    h = re.sub(r'\s+.*$', '', h).strip()
    return h or None


def slugify(n):
    return hashlib.md5(n.encode('utf-8')).hexdigest()[:10]


# ---------- 1. 建立索引 ----------
species = json.load(open(os.path.join(ROOT, 'src/data', SLUG + '.json'), encoding='utf-8'))
names = {s['n'] for s in species}
alias = json.load(open(os.path.join(ROOT, 'tools/aliases.json'), encoding='utf-8'))

idx = {}
for f in (sorted(glob.glob(os.path.join(FB, 'posts/album/*.json'))) if FB else []):
    try:
        d = json.load(open(f, encoding='utf-8'))
    except Exception:
        continue
    if not (isinstance(d, dict) and 'photos' in d):
        continue
    album = fix(d.get('name', ''))
    for p in d['photos']:
        nm = head_name(fix(p.get('description', '')))
        if not nm:
            continue
        nm = alias.get(nm, nm)
        if nm not in names:
            continue
        rel = p['uri'].split("this_profile's_activity_across_facebook/", 1)[-1]
        path = os.path.join(FB, rel)
        if not os.path.exists(path):
            continue
        ex = (p.get('media_metadata', {}).get('photo_metadata', {}).get('exif_data') or [{}])[0]
        ts = ex.get('taken_timestamp') or p.get('creation_timestamp') or 0
        idx.setdefault(nm, {})[path] = {'ts': ts, 'album': album}


# 圖說是一整句話時的補救：句首就是花名才算
long_names = sorted((n for n in names if len(n) >= 3), key=len, reverse=True)
for f in (sorted(glob.glob(os.path.join(FB, 'posts/album/*.json'))) if FB else []):
    try:
        d = json.load(open(f, encoding='utf-8'))
    except Exception:
        continue
    if not (isinstance(d, dict) and 'photos' in d):
        continue
    album = fix(d.get('name', ''))
    for p in d['photos']:
        de = fix(p.get('description', '') or '').strip()
        if not de:
            continue
        h = head_name(de)
        if h and alias.get(h, h) in names:
            continue
        hit = next((n for n in long_names if de.startswith(n)), None)
        if not hit:
            continue
        rel = p['uri'].split("this_profile's_activity_across_facebook/", 1)[-1]
        path = os.path.join(FB, rel)
        if not os.path.exists(path) or path in idx.get(hit, {}):
            continue
        ex = (p.get('media_metadata', {}).get('photo_metadata', {}).get('exif_data') or [{}])[0]
        ts = ex.get('taken_timestamp') or p.get('creation_timestamp') or 0
        idx.setdefault(hit, {})[path] = {'ts': ts, 'album': album}

# ---------- 1b. 自己補的照片 ----------
n_extra = 0
skipped = {}        # 花名 -> 沒收進來的檔名，最後統一報告
if os.path.isdir(EXTRA):
    def shot_time(path):
        """優先用 EXIF 的拍攝時間，沒有才用檔案時間。"""
        try:
            ex = Image.open(path).getexif()
            for tag in (36867, 36868, 306):      # DateTimeOriginal / Digitized / DateTime
                v = ex.get(tag)
                if v:
                    return int(datetime.datetime.strptime(str(v)[:19],
                               '%Y:%m:%d %H:%M:%S').timestamp())
        except Exception:
            pass
        return int(os.path.getmtime(path))

    # 標註工具說過「這張不是花」的檔名（植株／果／葉／其他），挑片時不要排前面
    try:
        PARTS = json.load(open(os.path.join(EXTRA, '.部位.json'), encoding='utf-8'))
    except Exception:
        PARTS = {}
    if PARTS:
        print(f'非花照片 {len(PARTS)} 張（植株／果／葉），不會被選成第一張')

    def add_extra(nm, path):
        global n_extra
        nm = alias.get(nm, nm)
        if nm not in names:
            # 主檔沒有這種花，或主檔把它標成「不收錄」。
            # 收起來最後一次講清楚——以前一張印一行，夾在幾百行裡根本看不到。
            skipped.setdefault(nm, []).append(os.path.basename(path))
            return
        # 鍵是「花名/檔名」（檔名會重複）。舊版的小抄只有檔名，所以留一個退路。
        # 同名照片歸檔時會加 _1、_2，查不到就把那個尾巴去掉再試一次。
        stem = os.path.splitext(os.path.basename(path))[0]
        bare = re.sub(r'_\d+$', '', stem)
        part = (PARTS.get(nm + '/' + stem.lower())
                or PARTS.get(nm + '/' + bare.lower())
                or PARTS.get(stem) or '')
        idx.setdefault(nm, {})[path] = {'ts': shot_time(path),
                                        'album': '自己補的' + (f'・{part}' if part else ''),
                                        'own': not part, 'part': part}
        n_extra += 1
    for e in sorted(os.listdir(EXTRA)):
        p = os.path.join(EXTRA, e)
        if os.path.isdir(p):
            for f2 in sorted(os.listdir(p)):
                if f2.lower().endswith(EXTS):
                    add_extra(e.strip(), os.path.join(p, f2))
        elif e.lower().endswith(EXTS):
            add_extra(re.split(r'[-_ ]\d*$|\d+$', os.path.splitext(e)[0])[0].strip(), p)
    print(f'自己補的照片 {n_extra} 張')
else:
    os.makedirs(EXTRA, exist_ok=True)
    print(f'（可以把自己的照片放到 {EXTRA}）')

# ---------- 1c. 上次做好的網站圖，本身就是一個來源 ----------
# FB 匯出不在了，對那一千多種花來說，上次做好的 public/p/<slug>/ 就是
# 它們唯一剩下的照片。把這些圖收成候選照片，這份資料庫才站得住，
# 不再靠一個幾十 GB 的外部資料夾活著。
#
# 兩個關鍵：
#  1. 固定編號從檔名還原（檔名就是「第幾張-編號.jpg」），你挑過的片才對得上。
#     編號原本是用「來源檔案路徑」算的，路徑變了編號就會變，挑選就全部失效。
#  2. 來源是「自己補的」那些不收——那些原檔還在 花曆更新/照片/ 裡，
#     上面已經收過一次了，再收一次會變成同一張照片出現兩次。
PUB = os.path.join(ROOT, 'public/p')
META = os.path.join(ROOT, 'src/photos', SLUG + '.json')
try:
    prev_meta = json.load(open(META, encoding='utf-8'))
except Exception:
    prev_meta = {}

n_rec = 0
for nm, v in prev_meta.items():
    if nm not in names:          # 主檔已經改成不收錄或改了名，不要救回來
        continue
    for ph in v.get('ph', []):
        if str(ph.get('a') or '').startswith('自己補的'):
            continue
        path = os.path.join(PUB, v['s'], f"{ph['i']}-{ph['v']}.jpg")
        if not os.path.exists(path) or path in idx.get(nm, {}):
            continue
        try:
            ts = int(datetime.datetime.strptime(ph['d'], '%Y-%m-%d').timestamp()) if ph.get('d') else 0
        except Exception:
            ts = 0
        idx.setdefault(nm, {})[path] = {'ts': ts, 'album': ph.get('a') or '已完成的網站圖',
                                        'rec': True, 'k': ph['v'], 'i': ph['i'],
                                        'part': ph.get('t') or ''}
        n_rec += 1
if n_rec:
    print(f'沿用上次做好的網站圖 {n_rec} 張（原檔不在了，但圖還在）')


# --- 同一張照片收到兩次就只留一張 ---
# 自己補進 照片/ 的，有一天也可能出現在 FB 匯出裡（同一張貼過 FB）。
# 檔案路徑不一樣，但內容一樣，所以用「檔案大小＋前 64KB 的指紋」認同一張，
# 自己補的那一份留著（有標註部位、畫質也是原檔），FB 那一份丟掉。
def sig(path):
    try:
        with open(path, 'rb') as fh:
            return (os.path.getsize(path), hashlib.md5(fh.read(65536)).hexdigest())
    except Exception:
        return (0, path)


n_dup = 0
for nm, photos in idx.items():
    best = {}
    for path, meta in list(photos.items()):
        s = sig(path)
        if s in best:
            n_dup += 1
            keep_new = bool(meta.get('own') or meta.get('part'))
            old = photos[best[s]]
            if keep_new and not (old.get('own') or old.get('part')):
                del photos[best[s]]; best[s] = path      # 換成自己補的那一份
            else:
                del photos[path]
        else:
            best[s] = path
if n_dup:
    print(f'同一張照片收到兩次的 {n_dup} 張，已經只留一份')

total = sum(len(v) for v in idx.values())
print(f'對到 {len(idx)} 種花、{total} 張照片')

had = len(prev_meta)
if total == 0:
    print('找不到任何照片來源，維持原樣不動。')
    sys.exit(0)
# 這次完全沒有來源、連上次的圖也不在的花，沿用舊資料，不要讓它變成沒照片
keep = {nm: v for nm, v in prev_meta.items() if nm not in idx and nm in names}
if keep:
    print(f'沿用上次的資料 {len(keep)} 種（連做好的圖都找不到）')
if had and len(idx) < had * 0.7:
    print(f'※ 這次只對到 {len(idx)} 種，上次有 {had} 種。')
    print('  已經做好的圖不會被刪掉，但如果你不是只想補幾種花，')
    print('  檢查一下 FB 匯出資料夾還在不在。')

# ---------- 2. 評分 + 做挑片縮圖 ----------
os.makedirs(PICKER, exist_ok=True)
THUMBS = os.path.join(PICKER, 'thumbs')
os.makedirs(THUMBS, exist_ok=True)

scored = {}
done = 0
n_dup = 0
t0 = time.time()
for nm, photos in sorted(idx.items()):
    sg = slugify(nm)
    td = os.path.join(THUMBS, sg)
    shutil.rmtree(td, ignore_errors=True)
    os.makedirs(td, exist_ok=True)
    rows = []
    for path, meta in sorted(photos.items(), key=lambda x: -x[1]['ts']):
        # 沿用的圖要用原本的編號，不能用路徑重算，否則挑過的片會對不上
        k = meta.get('k') or hashlib.md5(path.encode('utf-8')).hexdigest()[:8]
        try:
            im = Image.open(path)
            im.draft('RGB', (640, 640))          # JPEG 快速降尺寸解碼
            im = ImageOps.exif_transpose(im).convert('RGB')
        except Exception:
            continue
        g = im.convert('L')
        g.thumbnail((360, 360), Image.BILINEAR)
        # 銳利度：邊緣強度的變異
        e = g.filter(ImageFilter.FIND_EDGES)
        sharp = ImageStat.Stat(e).stddev[0]
        # 主體：中央區域比整體亮度對比（特寫通常中央變化大）
        w, h = g.size
        c = g.crop((w // 4, h // 4, w * 3 // 4, h * 3 // 4))
        center = ImageStat.Stat(c).stddev[0]
        yr = datetime.date.fromtimestamp(meta['ts']).year if meta['ts'] else 2023
        score = sharp * 1.0 + center * 0.6 + max(0, yr - 2023) * 3.0
        if meta.get('own'):
            score += 10000          # 自己補的照片一律優先
        elif meta.get('rec') and not meta.get('part'):
            # 上次入選的圖：排在植株／果／葉前面，但讓給自己新補的花特寫。
            # 減 i 是為了保持上次的先後順序。
            score += 3000 - meta.get('i', 1) * 10
        elif meta.get('part'):
            score -= 5000           # 植株／果／葉：沒有花的照片可用時才拿來頂
        tn = ImageOps.fit(im, (220, 220), Image.LANCZOS, centering=(.5, .45))
        tn.save(os.path.join(td, f'{k}.jpg'), 'JPEG', quality=58, optimize=True)
        rows.append({'k': k, 'p': path, 'ts': meta['ts'], 'a': meta['album'],
                     'rec': meta.get('rec', False),
                     'sc': round(score, 1), 'own': bool(meta.get('own')),
                     't': meta.get('part', ''),
                     'd': datetime.date.fromtimestamp(meta['ts']).isoformat() if meta['ts'] else ''})
        done += 1
        if done % 500 == 0:
            print(f'  評分 {done}/{total}  ({time.time()-t0:.0f} 秒)')
    # 同一張照片可能從兩個來源各進來一次：FB 匯出的原檔，和從 public/p 救回來的。
    # 兩筆的編號（k）一樣、路徑不一樣，所以自動挑選會把它當成兩張不同的照片，
    # 湊不滿 4 張時的補位那一段就會把同一張挑兩次。這裡照編號去重，
    # 同一個編號留分數高的那一筆（通常就是原檔），順序不變。
    if len(rows) > 1:
        best = {}
        for r in rows:
            o = best.get(r['k'])
            if o is None or r['sc'] > o['sc']:
                best[r['k']] = r
        if len(best) < len(rows):
            n_dup += len(rows) - len(best)
            rows = [r for r in rows if r is best[r['k']]]
    scored[nm] = {'s': sg, 'all': rows}

print(f'評分完成，{done} 張，{time.time()-t0:.0f} 秒')
if n_dup:
    print(f'  同一張照片重複進來 {n_dup} 筆，已經合併（原檔與 public/p 救回來的那份）')

# ---------- 3. 決定每種用哪 4 張 ----------
picks_file = os.path.join(ROOT, 'tools/photo_picks.json')
raw = json.load(open(picks_file, encoding='utf-8')) if os.path.exists(picks_file) else {}
# 新版挑片工具匯出的是 {_v:2, picks:{}, bans:{}}；舊版是 {花名: [編號…]}
if isinstance(raw, dict) and raw.get('_v') == 2:
    manual = raw.get('picks') or {}
    banned = {k: set(v) for k, v in (raw.get('bans') or {}).items() if v}
else:
    manual, banned = raw, {}
if banned:
    print(f'標成「不要用」的：{sum(len(v) for v in banned.values())} 張、{len(banned)} 種')
    for nm, info in scored.items():
        bad = banned.get(nm)
        if bad:
            info['all_raw'] = info['all']          # 挑片工具還是要看得到，才解除得掉
            info['all'] = [r for r in info['all'] if r['k'] not in bad]
            if not info['all']:
                print(f'  ! {nm} 的照片全部標成不要用，網站上這種花會顯示「照片準備中」')

# 舊版的手動指定是「第幾張」，照片一增減就會對到別張。這裡換算成固定編號，只做一次。
if any(isinstance(v, list) and v and isinstance(v[0], int) for v in manual.values()):
    conv, drop = {}, []
    for nm, want in manual.items():
        rows = scored.get(nm, {}).get('all', [])
        if not rows:
            continue
        if not (want and isinstance(want[0], int)):
            conv[nm] = want; continue
        if any(r.get('own') for r in rows):
            drop.append(nm); continue          # 有自己補的照片，順序已變，交給自動挑選
        got = [rows[i]['k'] for i in want if 0 <= i < len(rows)]
        if got:
            conv[nm] = got
    shutil.copy2(picks_file, picks_file + '.bak')
    json.dump(conv, open(picks_file, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    manual = conv
    print(f'手動指定已換成固定編號（舊檔備份為 photo_picks.json.bak）')
    if drop:
        print(f'  這幾種有自己補的照片，順序變了，改用自動挑選，請重新挑一次：{"、".join(drop)}')

# 挑片工具只列得出「這次有來源」的花。沒被列出來的花，它在匯出檔裡的缺席
# 不代表你取消了挑選，但程式分不出來——匯出一次就會把其餘的挑選清空。
# 所以每次跑完存一份完整的挑選，這次沒列到的就從那裡補回來。
PKBAK = os.path.join(ROOT, 'tools/data/挑選備份.json')
try:
    pk_bak = json.load(open(PKBAK, encoding='utf-8'))
except Exception:
    pk_bak = {}
if not isinstance(pk_bak, dict):
    pk_bak = {}
restored = 0
for nm, v in (pk_bak.get('picks') or {}).items():
    if nm not in manual and nm not in scored:
        manual[nm] = v
        restored += 1
for nm, v in (pk_bak.get('bans') or {}).items():
    if nm not in banned and nm not in scored and v:
        banned[nm] = set(v)
if restored:
    print(f'從備份補回 {restored} 種的挑選（挑片工具這次沒有列到它們）')

print(f'手動指定 {len(manual)} 種')


def auto_pick(rows):
    """自己補的照片一律優先；其餘按分數，同一天最多取一張，湊不滿再放寬。"""
    out = [r for r in rows if r.get('own')][:N_PICK]
    seen = set()
    for r in sorted((r for r in rows if not r.get('own')), key=lambda r: -r['sc']):
        if len(out) >= N_PICK:
            break
        if r['d'] and r['d'] in seen:
            continue
        seen.add(r['d']); out.append(r)
    if len(out) < N_PICK:
        for r in sorted(rows, key=lambda r: -r['sc']):
            if len(out) >= N_PICK:
                break
            if r not in out:
                out.append(r)
    return out


# ---------- 4. 產生網站用圖 ----------
os.makedirs(PUB, exist_ok=True)

meta_out = dict(keep)          # 先放沿用的，這次重做的下面再蓋上去
nfiles = 0
lost_picks = []
t0 = time.time()
for nm, info in sorted(scored.items()):
    rows = info['all']
    if not rows:
        continue
    if nm in manual:
        # 你挑過的就照你挑的，一張不多一張不少、順序照舊。
        # 以前少數幾張對不到就默默往前遞補，等於你挑的被程式改掉了。
        want = manual[nm]
        by_k = {r['k']: r for r in rows}
        chosen = [by_k[k] for k in want if k in by_k][:N_PICK]
        lost = [k for k in want if k not in by_k]
        if lost:
            lost_picks.append((nm, len(lost), len(chosen)))
        if not chosen:                 # 真的一張都找不到了才退回自動挑選
            chosen = auto_pick(rows)
    else:
        chosen = auto_pick(rows)
    d = os.path.join(PUB, info['s'])
    os.makedirs(d, exist_ok=True)
    items = []
    for i, r in enumerate(chosen, 1):
        # 沿用的圖本來就是上次壓好的成品。重新壓一次等於再掉一層畫質，
        # 每跑一次掉一層。所以位置沒變就不動它，位置變了就複製過去。
        if r.get('rec'):
            src_b, src_t = r['p'], r['p'][:-4] + 't.jpg'
            dst_b, dst_t = f'{d}/{i}-{r["k"]}.jpg', f'{d}/{i}-{r["k"]}t.jpg'
            if os.path.exists(src_t):
                try:
                    if os.path.abspath(src_b) != os.path.abspath(dst_b):
                        shutil.copy2(src_b, dst_b)
                        shutil.copy2(src_t, dst_t)
                    it = {'i': i, 'v': r['k'], 'd': r['d'], 'a': r['a']}
                    if r.get('t'):
                        it['t'] = r['t']
                    items.append(it)
                    nfiles += 2
                    continue
                except OSError:
                    pass
        try:
            im = Image.open(r['p'])
            im = ImageOps.exif_transpose(im).convert('RGB')
        except Exception:
            continue
        # 檔名帶上這張照片的固定編號。以前叫 1.jpg、2.jpg，換了照片網址卻一樣，
        # 瀏覽器和 Cloudflare 就繼續給舊圖；帶了編號，換照片＝換網址，一定看得到新的。
        v = r['k']
        big = im.copy()
        big.thumbnail((1280, 1280), Image.LANCZOS)
        big.save(f'{d}/{i}-{v}.jpg', 'JPEG', quality=78, optimize=True, progressive=True)
        th = ImageOps.fit(im, (480, 480), Image.LANCZOS, centering=(.5, .45))
        th.save(f'{d}/{i}-{v}t.jpg', 'JPEG', quality=72, optimize=True)
        it = {'i': i, 'v': v, 'd': r['d'], 'a': r['a']}
        if r.get('t'):
            it['t'] = r['t']          # 網站上會在照片角落標「植株」「果」
        items.append(it)
        nfiles += 2
    if items:
        # 先寫新的，再清掉這個資料夾裡不屬於這次結果的舊檔。
        # 順序反過來的話，中途出錯就會留下一個空資料夾。
        want = {f'{it["i"]}-{it["v"]}{t}.jpg' for it in items for t in ('', 't')}
        for f2 in os.listdir(d):
            if f2 not in want:
                try:
                    os.remove(os.path.join(d, f2))
                except OSError:
                    pass
        meta_out[nm] = {'s': info['s'], 'ph': items}
    elif nm in prev_meta:
        meta_out[nm] = prev_meta[nm]      # 這次一張都做不出來，沿用舊的

# 沒有任何一種花用到的資料夾（花名改掉、或主檔改成不收錄）清掉，不然會越積越多。
# meta_out 這時候已經是完整的最終結果，不在裡面的就是真的沒人要了。
live = {v['s'] for v in meta_out.values()}
for e2 in os.listdir(PUB):
    p2 = os.path.join(PUB, e2)
    if os.path.isdir(p2) and e2 not in live:
        shutil.rmtree(p2, ignore_errors=True)

os.makedirs(os.path.join(ROOT, 'src/photos'), exist_ok=True)
json.dump(meta_out, open(os.path.join(ROOT, 'src/photos', SLUG + '.json'), 'w', encoding='utf-8'),
          ensure_ascii=False, separators=(',', ':'))

size = sum(os.path.getsize(os.path.join(dp, f))
           for dp, _, fs in os.walk(PUB) for f in fs)
print(f'網站圖完成：{len(meta_out)} 種、{nfiles} 個檔案、{size/1e6:.0f} MB、{time.time()-t0:.0f} 秒')
if lost_picks:
    print(f'  ! 這 {len(lost_picks)} 種你挑的照片有找不到的（檔案被刪掉或換了位置），'
          '沒有自動補別張，請重挑：')
    for nm, n, keep in lost_picks[:20]:
        print(f'    {nm}　少了 {n} 張' + (f'，還剩 {keep} 張' if keep else '，全部不見，暫時用自動挑選'))

# ---------- 5. 挑片工具索引 ----------
# 這一批新加的照片是哪些：跟上次跑完存下來的清單比對。
# 沒有新的（例如挑完片回來再跑一次）就沿用上一批，這樣「新增照片」篩選不會消失。
SNAP = os.path.join(ROOT, 'tools/data/照片快照.json')
now_keys = {nm: {r['k'] for r in v.get('all_raw', v['all'])} for nm, v in scored.items()}
try:
    snap = json.load(open(SNAP, encoding='utf-8'))
except Exception:
    snap = {}
old_keys = snap.get('keys') or {}
fresh = {nm: sorted(ks - set(old_keys.get(nm, ())))
         for nm, ks in now_keys.items() if ks - set(old_keys.get(nm, ()))}
if not old_keys:
    # 第一次用：拿不到上一批，就把最近 30 天拍的當成這一批
    cut = time.time() - 30 * 86400
    fresh = {nm: sorted(r['k'] for r in v.get('all_raw', v['all']) if r['ts'] and r['ts'] >= cut)
             for nm, v in scored.items()}
    fresh = {nm: ks for nm, ks in fresh.items() if ks}
    batch = '最近 30 天拍的'
elif fresh:
    batch = datetime.date.today().isoformat()
else:
    fresh = {nm: [k for k in ks if k in now_keys.get(nm, ())]
             for nm, ks in (snap.get('new') or {}).items()}
    fresh = {nm: ks for nm, ks in fresh.items() if ks}
    batch = snap.get('batch', '')
n_fresh = sum(len(v) for v in fresh.values())
print(f'這一批新增 {n_fresh} 張、{len(fresh)} 種'
      + (f'（{batch}）' if batch else '') if n_fresh else '這一批沒有新照片')
# 這次沒跑到的花沿用上次的清單，否則 FB 匯出回來那天，
# 它們的照片會全部被當成「新增照片」，挑片工具的新增篩選就廢了。
keys_out = {nm: sorted(ks) for nm, ks in now_keys.items()}
for nm, ks in old_keys.items():
    keys_out.setdefault(nm, sorted(ks))
json.dump({'batch': batch, 'new': fresh, 'keys': keys_out},
          open(SNAP, 'w', encoding='utf-8'), ensure_ascii=False)


def ph_row(nm, r):
    o = {'k': r['k'], 'd': r['d'], 'a': r['a']}
    if r['k'] in banned.get(nm, ()):
        o['x'] = 1
    if r['k'] in fresh.get(nm, ()):
        o['w'] = 1
    # 自己拍、走過標註工具的照片才有觀測記錄，才改得了花名。
    # 檔名給挑片工具，它要用來產「訂正」用的記錄。
    if str(r.get('a') or '').startswith('自己補的'):
        o['f'] = os.path.basename(r['p'])
        if r.get('t'):
            o['t'] = r['t']
    return o


# 挑片工具要看得到被排除的照片才能解除，所以這裡用未過濾的 all_raw
pick_idx = {nm: {'s': v['s'],
                 'n': len(v.get('all_raw', v['all'])),
                 'nw': len(fresh.get(nm, ())),
                 'nd': max((r['d'] for r in v.get('all_raw', v['all']) if r['d']), default=''),
                 'ph': [ph_row(nm, r) for r in v.get('all_raw', v['all'])]}
            for nm, v in scored.items() if v.get('all_raw', v['all'])}
current = {nm: [r['k'] for r in
                ([x for k in manual[nm] for x in scored[nm]['all'] if x['k'] == k]
                 if nm in manual else auto_pick(scored[nm]['all']))]
           for nm in pick_idx}
blob = json.dumps({'species': pick_idx, 'current': current, 'batch': batch},
                  ensure_ascii=False, separators=(',', ':'))

sys.path.insert(0, os.path.join(ROOT, 'tools'))
from picker_tpl import PICKER_HTML  # noqa: E402
html = PICKER_HTML.replace('__DATA__', blob)
with open(os.path.join(PICKER, '挑片.html'), 'w', encoding='utf-8') as fh:
    fh.write(html)

print(f'挑片工具寫到 {PICKER}/挑片.html（{len(pick_idx)} 種）')
json.dump({'picks': manual, 'bans': {k: sorted(v) for k, v in banned.items() if v}},
          open(PKBAK, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

if skipped:
    n = sum(len(v) for v in skipped.values())
    print()
    print(f'★ 有 {n} 張照片沒有收進來，因為主檔裡沒有這 {len(skipped)} 種花，'
          '或是把它標成了「不收錄」：')
    for nm in sorted(skipped):
        fs = skipped[nm]
        print(f'    {nm}　{len(fs)} 張　（照片在 花曆更新/照片/{nm}/：'
              + '、'.join(fs[:3]) + ('…' if len(fs) > 3 else '') + '）')
    print('  要讓它出現在挑片工具和網站上，去主檔把那一列的「狀態修正」清掉或改成「現存」，')
    print('  主檔完全沒有這種花的話，先把花名和區域加進去，再跑一次 update.py。')

if len(sys.argv) <= 2:
    print('\n完成。接著執行：')
    print('  npm run build && git add -A && git commit -m "加上照片" && git push')
