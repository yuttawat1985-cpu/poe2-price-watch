/* ============================================================
   PoE2 Price Watch — cloud layer (Firebase Auth + Firestore)
   Replaces the old local HTTP API with the same endpoint shapes,
   so the existing UI code keeps working unchanged.
   ============================================================ */
(function () {
  const CFG = window.FIREBASE_CONFIG || {};
  const configured = !!(CFG.apiKey && CFG.projectId);
  /* The single site administrator. Everyone else only manages their own data. */
  const ADMIN_UID = '84SLEUmDCWcBsFIk15u50etoexh2';
  let auth = null, db = null, UID = null, EMAIL = null, unsubs = [];
  let booted = false;

  const cache = { watches: [], alerts: [], user: {}, rates: {}, meta: {} };
  const SD = {
    items: { entries: [], categories: [], fetched_at: null },
    stats: { entries: [], groups: [], fetched_at: null },
    currencies: [],
    hints: {}
  };

  const rid = () => Math.random().toString(16).slice(2, 10) + Date.now().toString(16).slice(-4);
  const nowIso = () => new Date().toISOString();

  /* ---------------- auth gate ---------------- */
  function gate(show, msg) {
    let el = document.getElementById('authGate');
    if (!el) {
      el = document.createElement('div');
      el.id = 'authGate';
      el.style.cssText = 'position:fixed;inset:0;z-index:9999;display:grid;place-items:center;' +
        'background:radial-gradient(circle at 50% 30%,#17130d,#08070a 70%);padding:24px;text-align:center';
      el.innerHTML =
        '<div style="max-width:340px;background:rgba(20,18,15,.94);border:1px solid #4a3f2b;' +
        'border-radius:18px;padding:28px 22px;box-shadow:0 18px 50px rgba(0,0,0,.55)">' +
        '<div style="width:52px;height:52px;margin:0 auto 14px;border-radius:14px;display:grid;' +
        'place-items:center;background:radial-gradient(circle at 30% 20%,#3b2f1b,#17130d 70%);' +
        'border:1px solid #4a3f2b;color:#efd39a;font-weight:800">P2</div>' +
        '<h2 style="margin:0 0 6px;font-size:18px;color:#ece5d6">PoE2 Price Watch</h2>' +
        '<p style="margin:0 0 18px;font-size:12.5px;line-height:1.6;color:#9d9381">' +
        'เข้าสู่ระบบด้วยบัญชี Google เพื่อเก็บรายการเฝ้าราคาและแจ้งเตือนของคุณแยกจากคนอื่น</p>' +
        '<button id="gateBtn" style="width:100%;padding:13px 16px;border-radius:12px;border:1px solid #c9a45f;' +
        'background:#c9a45f;color:#1a1509;font-weight:700;font-size:14px;cursor:pointer">' +
        'เข้าสู่ระบบด้วย Google</button>' +
        '<p id="gateMsg" style="margin:12px 0 0;font-size:11.5px;color:#e07a6a;min-height:16px"></p></div>';
      document.body.appendChild(el);
      el.querySelector('#gateBtn').onclick = signIn;
    }
    el.style.display = show ? 'grid' : 'none';
    if (msg) el.querySelector('#gateMsg').textContent = msg;
  }

  function signIn() {
    if (!auth) return;
    const provider = new firebase.auth.GoogleAuthProvider();
    provider.setCustomParameters({ prompt: 'select_account' });
    auth.signInWithPopup(provider).catch(err => {
      const box = document.getElementById('gateMsg');
      if (box) box.textContent = err && err.code === 'auth/popup-blocked'
        ? 'เบราว์เซอร์บล็อกหน้าต่างล็อกอิน — กดอีกครั้งหรืออนุญาตป๊อปอัป'
        : 'เข้าสู่ระบบไม่สำเร็จ: ' + (err && err.message ? err.message : err);
    });
  }

  function accountChip(email) {
    let el = document.getElementById('acctChip');
    if (!el) {
      el = document.createElement('button');
      el.id = 'acctChip';
      el.className = 'iconbtn';
      el.style.cssText = 'width:auto;padding:0 12px;font-size:11.5px;gap:6px;display:flex;align-items:center';
      el.innerHTML = '<span style="max-width:110px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' +
        (email || 'บัญชี') + '</span><span style="opacity:.7">ออก</span>';
      el.onclick = () => { if (confirm('ออกจากระบบ?')) auth.signOut(); };
      const top = document.querySelector('header.top');
      const space = top && top.querySelector('.hspace');
      if (space && space.parentNode) space.parentNode.insertBefore(el, space.nextSibling);
      else if (top) top.appendChild(el);
    }
    el.title = email || '';
  }

  /* ---------------- static data ---------------- */
  async function loadStatic() {
    const get = async (p, fb) => {
      try { const r = await fetch(p, { cache: 'no-cache' }); return r.ok ? await r.json() : fb; }
      catch (e) { return fb; }
    };
    const [items, stats, cur, hints] = await Promise.all([
      get('data/items.json', { entries: [], categories: [] }),
      get('data/stats.json', { entries: [], groups: [] }),
      get('data/currencies.json', []),
      get('data/th_mod_hints.json', {})
    ]);
    SD.items = items; SD.stats = stats; SD.currencies = cur; SD.hints = hints || {};
  }

  /* ---------------- state ---------------- */
  function buildState() {
    const w = cache.watches.slice();
    const alerts = cache.alerts.slice()
      .sort((a, b) => String(b.created || '').localeCompare(String(a.created || '')))
      .slice(0, 200);
    const u = cache.user || {};
    const settings = {
      league: u.league || 'Standard',
      default_interval: u.default_interval || 10,
      max_age_hours: u.max_age_hours || 72,
      toast: false,
      ntfy_topic: u.ntfy_topic || '',
      port: null
    };
    const histIdx = {}, spark = {};
    w.forEach(x => {
      const h = x.history || [];
      histIdx[x.id] = { points: h.length, last: h.length ? h[h.length - 1] : null };
      spark[x.id] = h.slice(-24);
    });
    return {
      watches: w,
      alerts,
      unread: alerts.filter(a => !a.read).length,
      history_index: histIdx,
      spark,
      settings,
      rates: (cache.rates && cache.rates.rates) || {},
      rates_at: (cache.rates && cache.rates.at) || null,
      rates_auto: u.rates_auto !== false,
      currencies: SD.currencies,
      leagues: (cache.meta.leagues && cache.meta.leagues.length ? cache.meta.leagues : [settings.league]),
      categories: SD.items.categories || [],
      items_at: SD.items.fetched_at || null,
      mod_groups: SD.stats.groups || [],
      mods_at: SD.stats.fetched_at || null,
      mod_count: (SD.stats.entries || []).length,
      errors: null,
      last_call: (cache.meta.status && cache.meta.status.last_call) || null,
      rate_wait_until: null,
      server_time: nowIso(),
      public_url: location.origin + location.pathname,
      is_admin: UID === ADMIN_UID,
      email: EMAIL || '',
      uid: UID || ''
    };
  }

  function matchStats(q, group, limit) {
    const term = (q || '').trim().toLowerCase();
    const words = term ? term.split(/\s+/).filter(Boolean) : [];
    let mapped = words;
    if (term && SD.hints && SD.hints[term]) mapped = SD.hints[term].slice();
    const rows = [];
    for (const e of SD.stats.entries || []) {
      if (group && e.group !== group) continue;
      if (mapped.length) {
        const hay = (e.text + ' ' + e.id).toLowerCase();
        if (!mapped.every(t => hay.indexOf(String(t).toLowerCase()) >= 0)) continue;
      }
      rows.push(e);
      if (rows.length >= limit) break;
    }
    return rows;
  }

  /* ---------------- api router ---------------- */
  async function cloudApi(path, opts) {
    opts = opts || {};
    const parts = String(path).split('?');
    const p = parts[0];
    const params = new URLSearchParams(parts[1] || '');
    const body = opts.body ? JSON.parse(opts.body) : {};
    const col = n => db.collection(n);

    switch (p) {
      case '/api/state':
        return buildState();

      case '/api/items': {
        const q = (params.get('q') || '').trim().toLowerCase();
        const cat = params.get('cat') || '';
        const rows = [];
        for (const e of SD.items.entries || []) {
          if (cat && e.cat !== cat) continue;
          if (q && e.label.toLowerCase().indexOf(q) < 0 && e.type.toLowerCase().indexOf(q) < 0) continue;
          rows.push(e);
          if (rows.length >= 80) break;
        }
        return { items: rows, total: (SD.items.entries || []).length, categories: SD.items.categories || [] };
      }

      case '/api/stats': {
        const rows = matchStats(params.get('q') || '', params.get('group') || '',
          Math.max(1, Math.min(200, parseInt(params.get('limit') || '80', 10) || 80)));
        return { mods: rows, total: (SD.stats.entries || []).length, groups: SD.stats.groups || [], fetched_at: SD.stats.fetched_at };
      }

      case '/api/history': {
        const id = params.get('watch') || '';
        const hours = Math.max(1, Math.min(720, parseInt(params.get('hours') || '168', 10) || 168));
        const w = cache.watches.find(x => x.id === id);
        const since = Date.now() - hours * 3600 * 1000;
        const points = (w && w.history ? w.history : []).filter(x => new Date(x.t).getTime() >= since);
        return { points };
      }

      case '/api/watches/save': {
        const prev = body.id ? (cache.watches.find(x => x.id === body.id) || {}) : {};
        const watch = Object.assign({
          icon: '', last_check: null, last_status: null, last_error: null,
          cheapest: null, check_count: 0, created: nowIso(), history: [], alerted: []
        }, prev, body, { id: body.id || rid(), next_check: 0, updated: nowIso() });
        watch.enabled = watch.enabled !== false;
        await col('watches').doc(watch.id).set({ uid: UID, data: JSON.stringify(watch) });
        return { ok: true, id: watch.id };
      }

      case '/api/watches/delete': {
        const id = body.id;
        const mine = cache.alerts.filter(a => a.watch_id === id);
        await Promise.all(mine.map(a => col('alerts').doc(a.id).delete()));
        await col('watches').doc(id).delete();
        return { ok: true };
      }

      case '/api/watches/toggle': {
        const w = cache.watches.find(x => x.id === body.id);
        if (!w) return { ok: false };
        w.enabled = !w.enabled;
        if (w.enabled) w.next_check = 0;
        await col('watches').doc(w.id).set({ uid: UID, data: JSON.stringify(w) });
        return { ok: true, enabled: w.enabled };
      }

      case '/api/watches/check': {
        const w = cache.watches.find(x => x.id === body.id);
        if (w) {
          w.next_check = 0;
          await col('watches').doc(w.id).set({ uid: UID, data: JSON.stringify(w) });
        }
        return { ok: true, queued: true };
      }

      case '/api/check-now': {
        await Promise.all(cache.watches.map(w => {
          w.next_check = 0;
          return col('watches').doc(w.id).set({ uid: UID, data: JSON.stringify(w) });
        }));
        return { ok: true, queued: true };
      }

      case '/api/alerts/read': {
        const ids = body.all ? cache.alerts.filter(a => !a.read).map(a => a.id) : (body.ids || []);
        await Promise.all(ids.map(id => {
          const a = cache.alerts.find(x => x.id === id);
          if (!a) return null;
          a.read = true;
          return col('alerts').doc(id).set({ uid: UID, data: JSON.stringify(a) });
        }));
        return { ok: true };
      }

      case '/api/alerts/clear': {
        await Promise.all(cache.alerts.map(a => col('alerts').doc(a.id).delete()));
        return { ok: true };
      }

      case '/api/settings': {
        const merged = Object.assign({}, cache.user || {}, body, { updated: nowIso() });
        cache.user = merged;
        await col('users').doc(UID).set({ uid: UID, data: JSON.stringify(merged) });
        return { ok: true };
      }

      case '/api/rates/refresh':
        return { ok: true, note: 'ระบบจะอัปเดตอัตรารอบถัดไป (ทุก ~10 นาที)' };

      case '/api/test-toast':
        return { ok: false };

      case '/api/test-ntfy': {
        const topic = ((cache.user || {}).ntfy_topic || '').trim();
        if (!topic) return { ok: false, topic: '' };
        try {
          const r = await fetch('https://ntfy.sh/' + encodeURIComponent(topic), {
            method: 'POST',
            headers: { 'Title': 'PoE2 Price Watch', 'Tags': 'moneybag' },
            body: 'ทดสอบแจ้งเตือนจาก PoE2 Price Watch'
          });
          return { ok: r.ok, topic };
        } catch (e) { return { ok: false, topic }; }
      }

      /* ---------------- admin (single owner account) ---------------- */
      case '/api/admin/overview': {
        if (UID !== ADMIN_UID) return { admin: false };
        const usersSnap = await col('users').get();
        const watchSnap = await col('watches').get();
        const alertSnap = await col('alerts').get();
        const counts = {}, alertCounts = {};
        watchSnap.docs.forEach(d => { const uid = (d.data() || {}).uid; if (uid) counts[uid] = (counts[uid] || 0) + 1; });
        alertSnap.docs.forEach(d => { const uid = (d.data() || {}).uid; if (uid) alertCounts[uid] = (alertCounts[uid] || 0) + 1; });
        const map = {};
        usersSnap.docs.forEach(d => {
          let u = {};
          try { u = JSON.parse((d.data() || {}).data || '{}'); } catch (e) { }
          map[d.id] = {
            uid: d.id, email: u.email || '', league: u.league || '',
            created: u.created || '', watches: counts[d.id] || 0, alerts: alertCounts[d.id] || 0
          };
        });
        Object.keys(counts).forEach(uid => {
          if (!map[uid]) map[uid] = { uid, email: '', league: '', created: '', watches: counts[uid], alerts: alertCounts[uid] || 0 };
        });
        const users = Object.values(map).sort((a, b) => String(b.created).localeCompare(String(a.created)));
        return {
          admin: true, users,
          totals: { users: users.length, watches: watchSnap.size, alerts: alertSnap.size }
        };
      }

      case '/api/admin/check-all': {
        if (UID !== ADMIN_UID) return { ok: false };
        const all = await col('watches').get();
        await Promise.all(all.docs.map(d => {
          let w = {};
          try { w = JSON.parse((d.data() || {}).data || '{}'); } catch (e) { }
          w.next_check = 0;
          return d.ref.set({ uid: (d.data() || {}).uid || '', data: JSON.stringify(w) });
        }));
        return { ok: true, count: all.size };
      }

      case '/api/admin/delete-user': {
        if (UID !== ADMIN_UID) return { ok: false };
        const target = (body.uid || '').trim();
        if (!target || target === UID) return { ok: false, error: 'invalid target' };
        const [w, a] = await Promise.all([
          col('watches').where('uid', '==', target).get(),
          col('alerts').where('uid', '==', target).get()
        ]);
        await Promise.all(w.docs.map(d => d.ref.delete())
          .concat(a.docs.map(d => d.ref.delete()))
          .concat([col('users').doc(target).delete()]));
        return { ok: true, removed: w.size + a.size };
      }

      default:
        return {};
    }
  }

  /* ---------------- live subscriptions ---------------- */
  function subscribe() {
    unsubs.forEach(f => { try { f(); } catch (e) { } });
    unsubs = [];
    const col = n => db.collection(n);

    unsubs.push(col('watches').where('uid', '==', UID).onSnapshot(snap => {
      cache.watches = snap.docs.map(d => {
        try { const o = JSON.parse(d.data().data || '{}'); o.id = d.id; return o; }
        catch (e) { return null; }
      }).filter(Boolean);
      refresh(true);
    }));

    unsubs.push(col('alerts').where('uid', '==', UID).onSnapshot(snap => {
      cache.alerts = snap.docs.map(d => {
        try { const o = JSON.parse(d.data().data || '{}'); o.id = o.id || d.id; return o; }
        catch (e) { return null; }
      }).filter(Boolean);
      refresh(true);
    }));

    unsubs.push(col('users').doc(UID).onSnapshot(doc => {
      cache.user = doc.exists ? JSON.parse(doc.data().data || '{}') : {};
      refresh(true);
    }));

    unsubs.push(col('meta').doc('rates').onSnapshot(doc => {
      cache.rates = doc.exists ? JSON.parse(doc.data().data || '{}') : {};
      refresh(true);
    }));

    unsubs.push(col('meta').doc('leagues').onSnapshot(doc => {
      cache.meta.leagues = doc.exists ? (JSON.parse(doc.data().data || '{}').leagues || []) : [];
      refresh(true);
    }));

    unsubs.push(col('meta').doc('status').onSnapshot(doc => {
      cache.meta.status = doc.exists ? JSON.parse(doc.data().data || '{}') : {};
      refresh(true);
    }));
  }

  let refreshTimer = null;
  function refresh(immediate) {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => { try { load(true); } catch (e) { } }, immediate ? 120 : 400);
  }

  /* ---------------- boot ---------------- */
  async function ensureUserDoc(user) {
    try {
      const ref = db.collection('users').doc(user.uid);
      const snap = await ref.get();
      let u = {};
      if (snap.exists) {
        try { u = JSON.parse(snap.data().data || '{}'); } catch (e) { u = {}; }
      }
      let changed = !snap.exists;
      if (!u.created) { u.created = nowIso(); changed = true; }
      if (user.email && u.email !== user.email) { u.email = user.email; changed = true; }
      if (changed) await ref.set({ uid: user.uid, data: JSON.stringify(u) });
    } catch (e) { }
  }

  async function bootCloud() {
    if (!configured) {
      gate(true, 'ยังไม่ได้ใส่ค่า Firebase — เปิดไฟล์ firebase-config.js แล้วใส่ค่าจาก Firebase Console');
      const btn = document.getElementById('gateBtn');
      if (btn) btn.disabled = true;
      return;
    }
    firebase.initializeApp(CFG);
    auth = firebase.auth();
    db = firebase.firestore();
    try { await db.enablePersistence({ synchronizeTabs: true }); } catch (e) { }
    await loadStatic();

    auth.onAuthStateChanged(async user => {
      if (!user) {
        UID = null;
        EMAIL = null;
        unsubs.forEach(f => { try { f(); } catch (e) { } });
        unsubs = [];
        gate(true);
        return;
      }
      UID = user.uid;
      EMAIL = user.email || '';
      gate(false);
      accountChip(EMAIL);
      ensureUserDoc(user);
      if (!booted) {
        booted = true;
        await load(true);
        setInterval(() => { if (!document.hidden) load(true); }, 30000);
        setInterval(() => { if (!document.hidden && S.view === 'dash') render(); }, 10000);
      }
      subscribe();
      refresh(true);
    });
  }

  window.cloudApi = cloudApi;
  window.bootCloud = bootCloud;
})();
