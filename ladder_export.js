// ladder_export.js: export your own Ladder (joinladder.com) workout journal to CSV.
//
// Meant to be run by your AI agent (see AGENTS.md) inside a Chrome tab where you are
// signed in at https://www.joinladder.com/app. It reads your journal through the same
// API the Ladder web app uses, with your own session. Nothing leaves the browser
// except those calls to Ladder, and the session token is never returned or logged.
//
// Options (set before running; all optional):
//   window.__LADDER_OPTS = { first: 'YYYY-MM-DD', last: 'YYYY-MM-DD', download: true }
//   first/last  date range; omit both for all history
//   download    true (default): save ladder-strength.csv and ladder-full.csv to Downloads
//               false: only keep the results in the page (see below)
//
// Runs in the background and returns 'started'. Poll window.__ladder:
//   status   'starting' ... 'done' | 'ERROR: ...'
//   done / total   progress counters
//   summary  { sessions, entries, kept, first, last, errors }
//   csvStrength / csvFull   the CSV text (strength = warm-ups and stretches removed)
//
// A week takes seconds; all history a few minutes. It pauses between calls on purpose.
(() => {
  const opts = window.__LADDER_OPTS || {};
  const FIRST = opts.first || '', LAST = opts.last || '', DOWNLOAD = opts.download !== false;

  const API = 'https://rocky-api.prod.ltdev.io';
  const CONCURRENCY = 2, PAUSE_MS = 250;
  const st = window.__ladder = { status: 'starting', done: 0, total: 0, errors: [] };
  const log = m => console.log('[ladder_export] ' + m);
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  let authErr = null;
  const ck = document.cookie.split(';').map(x => x.trim()).find(x => x.startsWith('joinladder.session='));
  if (!ck) { st.status = 'ERROR: not signed in to joinladder.com/app in this browser'; log(st.status); return st.status; }
  const TOKEN = decodeURIComponent(ck.slice('joinladder.session='.length));   // stays in this tab

  async function get(path, tries = 3) {
    for (let i = 0; i < tries; i++) {
      if (authErr) throw authErr;
      const r = await fetch(API + path, { headers: { Authorization: 'Bearer ' + TOKEN, Accept: 'application/json' } });
      if (r.ok) return r.json();
      if (r.status === 401 || r.status === 403) throw (authErr = new Error('signed out (' + r.status + '): sign in again and rerun'));
      if (r.status === 429 || r.status >= 500) { await sleep(2000 * (i + 1)); continue; }
      throw new Error(r.status + ' ' + path.split('?')[0]);
    }
    throw new Error('gave up on ' + path.split('?')[0]);
  }
  async function pool(items, fn) {
    let i = 0; st.total += items.length;
    const w = async () => { while (i < items.length && !authErr) { const it = items[i++]; try { await fn(it); } catch (e) { if (authErr) return; st.errors.push(String(e).slice(0, 120)); } st.done++; if (st.done % 20 === 0) log(st.done + ' / ' + st.total); await sleep(PAUSE_MS); } };
    await Promise.all(Array.from({ length: CONCURRENCY }, w));
    if (authErr) throw authErr;
  }

  // Warm-ups and stretches are left out of ladder-strength.csv (errs toward removing).
  const WARM = /activat|warm[\s-]?up|prim(e|ing)|mobili|stretch|opening|breath|cool[\s-]?down|recovery|hip love|pre ?& ?post|prep|flow|release|unwind/i;
  const STRETCHNAME = /stretch|circle|opener|mobility|world'?s greatest|cat[\s-]?cow|child'?s pose|pigeon|foam roll|lacrosse|breath|inchworm|windmill|thread the needle|90\/90|reach|open book|scorpion|dislocat|pose|release|deep hold|wall slide|shoulder roll|leg swing|thoracic|ex(terior|ternal) rotation/i;
  // Warm-up drills that are also real bodyweight strength work: removed only when the set has no plan
  // section to go by. In a warm-up section WARM already removes them; in a main block they stay.
  const DRILLNAME = /rotation|rotating|swing|march|walking lunge|halo|cossack|bird dog|dead bug|glute bridge|clamshell|fire hydrant|\b[yt][\s-]?raise|shoulder tap|pull[\s-]?apart|band/i;
  // weight_per_hand_lb: Ladder suggests the combined total for two-dumbbell moves, so a dumbbell weight is
  // halved unless the move uses one implement. A kettlebell move is taken as one kettlebell unless it says double.
  const ONE_WEIGHT = /goblet|(?<!delt )swing|single weight|pullover|halo|windmill|get[\s-]?up|suitcase|russian twist|around the world|woodchop|sit[\s-]?up|crunch|v[\s-]?up|single[\s-](arm|leg)|one[\s-](arm|hand)|•\s*(right|left)/i;
  const TWO_KB = /double|dual|\b2\s*(kb|kettlebells?)\b/i;
  const TOOLS = /foam roller|lacrosse ball|yoga block|resistance band/i;

  const download = (text, name) => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([text], { type: 'text/csv' })); a.download = name; document.body.appendChild(a); a.click(); a.remove(); };

  (async () => {
    try {
      log('starting');
      const uid = (await get('/users/me')).id;
      const eqMap = Object.fromEntries((await get('/equipment')).map(e => [e.id, e.name]));
      const famName = {};
      for (const m of (await get('/v1/getWorkoutJournalSummary?userID=' + uid)).workoutJournalMovementEntrySummaries) famName[m.movementFamilyID] = m.name;

      const qs = new URLSearchParams({ userID: uid });
      if (FIRST) qs.append('firstDateStr', FIRST);
      if (LAST) qs.append('lastDateStr', LAST);
      const sessions = (await get('/v1/listWorkoutSessions?' + qs)).workoutSessions || [];
      log(sessions.length + ' sessions; fetching sets');

      const ents = [], sess = {};
      await pool(sessions, async s => {
        const e = await get('/v1/listWorkoutJournalMovementEntries?workoutSessionID=' + s.id);
        const d = await get('/v1/getDetailedWorkoutSession?workoutSessionID=' + s.id);
        const mod = {};
        for (const sec of (d.workoutSessionDetail?.workoutMod?.sections || [])) for (const c of (sec.components || [])) for (const o of (c.origWorkoutComponentIDs || [])) mod[c.id] = o;
        const wk = (d.workouts || [])[0] || {};
        sess[s.id] = { ...s, name: wk.name, type: wk.type, dateStr: wk.dateStr, mod };
        for (const x of (e.workoutJournalMovementEntires || [])) ents.push(x);   // [sic] API spelling
      });

      const plans = {}, mvName = {};
      await pool([...new Set(Object.values(sess).map(s => s.workoutID).filter(Boolean))], async wid => {
        const w = await get('/workouts/' + wid);
        for (const m of (w.refMovements || [])) mvName[m.id] = { name: m.name, base: m.baseName, fam: m.movementFamilyID };
        plans[wid] = { comps: Object.fromEntries((w.sections || []).flatMap(s => (s.movements || []).map(m => [m.id, { sec: (s.name || '').trim(), name: m.name, category: m.category, reps: m.reps, intensity: m.intensity, dur: m.duration, weight: m.weight, famName: m.movementFamilyName, so: s.order }]))) };
      });
      await pool([...new Set(ents.map(x => x.movementID))].filter(id => id && !mvName[id]), async id => {
        const m = await get('/movements/' + id); mvName[id] = { name: m.name, base: m.baseName, fam: m.movementFamilyID || m.movementFamilyId };
      });

      const planFor = x => { const s = sess[x.workoutSessionID]; const p = s && plans[s.workoutID]; if (!p) return null;
        let c = p.comps[x.workoutComponentID], sub = false; if (!c && s.mod[x.workoutComponentID]) { c = p.comps[s.mod[x.workoutComponentID]]; sub = !!c; } return c ? { ...c, sub } : null; };
      const q = v => { if (v === undefined || v === null) return ''; const t = String(v); return /[",\n]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t; };
      const pct = v => /^P\d+$/.test(v || '') ? v.slice(1) : (v || '');
      const H = ['date','time','movement','variant','equipment','effort_pct','amrap','reps','weight_lb_logged','weight_per_hand_lb','est_1rm_lb','time_s','rounds','plan_workout','plan_type','plan_date','plan_section','plan_movement','plan_category','plan_reps','plan_effort_pct','plan_duration_s','plan_weight_cue','substituted','session_pct_complete','session_duration_min','session_rating','session_hr_avg','session_hr_max','session_kcal','stretch_warmup_reason','session_id','workout_id','entry_id','entry_ord','plan_section_order'];
      const rows = ents.map(x => {
        const mv = mvName[x.movementID] || {}; const c = planFor(x) || {}; const s = sess[x.workoutSessionID] || {};
        const movement = famName[mv.fam] || c.famName || mv.base || ''; const variant = mv.name || '';
        const eq = eqMap[x.equipmentID] || ''; const lb = x.massVal ?? '';
        const vm = variant + ' ' + movement;
        let per = ''; if (lb !== '' && /dumbbell|kettlebell/i.test(eq)) per = ONE_WEIGHT.test(vm) ? lb : (/dumbbell/i.test(eq) || TWO_KB.test(vm)) ? lb / 2 : lb;
        const why = []; if (TOOLS.test(eq)) why.push('recovery-tool'); if (/mobility/i.test(c.category || '')) why.push('category-mobility');
        if (lb === '' && WARM.test(c.sec || '')) why.push('warmup-section'); if (lb === '' && STRETCHNAME.test(movement)) why.push('stretch-name');
        if (lb === '' && !c.sec && DRILLNAME.test(movement)) why.push('drill-name');
        const [d, t] = (x.entryDTStr || '').split(' ');
        return [d, (t || '').slice(0, 8), movement, variant, eq, pct(x.intensity), x.intensity === 'AMRAP' ? 'Y' : '', x.numReps, lb, per, x.massOneRepMax, x.timeS, x.roundCount,
          s.name, s.type, (s.dateStr || '').slice(0, 10), c.sec, c.name, c.category, c.reps, pct(c.intensity), c.dur, c.weight, c.sub ? 'Y' : '',
          s.percentCompleted, s.timerDurationSeconds != null ? Math.round(s.timerDurationSeconds / 60) : '', s.rating, s.heartBPMAvg != null ? Math.round(s.heartBPMAvg) : '', s.heartBPMMax, s.burnedCaloriesKCal != null ? Math.round(s.burnedCaloriesKCal) : '',
          why.join('+'), x.workoutSessionID, s.workoutID, x.id, x.entryOrd ?? '', c.so ?? ''];
      }).sort((a, b) => (a[0] + a[1]).localeCompare(b[0] + b[1]) || (Number(a[34]) || 0) - (Number(b[34]) || 0));
      const toCsv = rs => [H.join(',')].concat(rs.map(r => r.map(q).join(','))).join('\n') + '\n';
      const kept = rows.filter(r => !r[30]);
      st.csvStrength = toCsv(kept); st.csvFull = toCsv(rows);
      const dates = rows.map(r => r[0]).filter(Boolean).sort();
      st.summary = { sessions: sessions.length, entries: rows.length, kept: kept.length, first: dates[0], last: dates[dates.length - 1], errors: st.errors.length };
      if (DOWNLOAD) { download(st.csvStrength, 'ladder-strength.csv'); setTimeout(() => download(st.csvFull, 'ladder-full.csv'), 800); }
      st.status = 'done';
      log('done: ' + JSON.stringify(st.summary));
      if (st.errors.length) log('errors: ' + st.errors.slice(0, 5).join(' | '));
    } catch (e) { st.status = 'ERROR: ' + String(e).slice(0, 200); log(st.status); }
  })();
  return 'started';
})();
