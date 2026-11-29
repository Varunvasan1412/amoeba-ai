import React, { useEffect, useMemo, useState } from 'react';
import { useAdmin } from '../../context/AdminContext';
import { apiFetch } from '../../utils/api';
import { toast } from 'react-toastify';
import {
  BookOpen, Check, X, Pencil, RefreshCcw, Search, Upload, Sparkles, Link2, ArrowRight, Loader2, Wand2, ThumbsDown, Brain,
} from 'lucide-react';

// ---------------------------------------------------------------- types (mirror backend/app/models/catalog.py)
interface Entity {
  id: number;
  name: string;
  description: string | null;
  synonyms: string[];
  menu_path: string | null;
  url: string;
  kind: string;
  actions: string[];
  primary_table: string | null;
  related_tables: string[];
  stage: string | null;
  confidence: string;
  status: string;
  source: string;
}

interface CatalogLinkRow {
  id: number;
  child_table: string;
  column: string;
  parent_table: string | null;
  display_column: string | null;
  choices: Record<string, string> | null;
  evidence: string | null;
  confidence: string;
  status: string;
}

interface FeedbackRow {
  id: number;
  question: string;
  answer: string;
  comment: string | null;
  status: string;
  created_at: string;
}

interface LearnedMeaning {
  phrase: string;
  picks: Record<string, number>;
  learned_default: string | null;
  learn_after: number;
  last_pick: string;
}

type Tab = 'screens' | 'links' | 'feedback' | 'meanings';
type StatusFilter = 'all' | 'draft' | 'approved' | 'rejected';

const badge = (text: string, tone: 'green' | 'amber' | 'red' | 'gray' | 'blue') => {
  const tones = {
    green: 'bg-green-50 text-green-700 border-green-200',
    amber: 'bg-amber-50 text-amber-700 border-amber-200',
    red: 'bg-red-50 text-red-700 border-red-200',
    gray: 'bg-gray-50 text-gray-600 border-gray-200',
    blue: 'bg-blue-50 text-blue-700 border-blue-200',
  };
  return <span className={`inline-block px-2 py-0.5 text-[11px] font-semibold rounded border ${tones[tone]}`}>{text}</span>;
};
// chat answers are markdown; show them as plain text here
const plain = (t: string) => (t || '').replace(/[*_`#>]+/g, '').replace(/\s+/g, ' ').trim();
const statusBadge = (s: string) => badge(s, s === 'approved' ? 'green' : s === 'rejected' ? 'red' : 'gray');
const confidenceBadge = (c: string) => badge(c, c === 'high' ? 'green' : c === 'medium' ? 'amber' : 'red');

const CatalogReviewPage: React.FC = () => {
  const { clientId } = useAdmin();
  const [tab, setTab] = useState<Tab>('screens');
  const [entities, setEntities] = useState<Entity[]>([]);
  const [links, setLinks] = useState<CatalogLinkRow[]>([]);
  const [feedback, setFeedback] = useState<FeedbackRow[]>([]);
  const [showReviewed, setShowReviewed] = useState(false);
  const [meanings, setMeanings] = useState<LearnedMeaning[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [showFormsToo, setShowFormsToo] = useState(false);
  const [allLinks, setAllLinks] = useState(false); // default: only links of tables that screens actually use

  // edit screen
  const [editing, setEditing] = useState<Entity | null>(null);
  const [editName, setEditName] = useState('');
  const [editSynonyms, setEditSynonyms] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [editTable, setEditTable] = useState('');

  // edit link
  const [editingLink, setEditingLink] = useState<CatalogLinkRow | null>(null);
  const [linkParent, setLinkParent] = useState('');
  const [linkDisplay, setLinkDisplay] = useState('');

  // try a phrase
  const [phrase, setPhrase] = useState('');
  const [tryResult, setTryResult] = useState<{ shortlist: string[]; opens: { name: string; url: string } | null } | null>(null);
  const [trying, setTrying] = useState(false);

  // import
  const [showImport, setShowImport] = useState(false);
  const [labeledFile, setLabeledFile] = useState<File | null>(null);
  const [relationsFile, setRelationsFile] = useState<File | null>(null);
  const [appBase, setAppBase] = useState('');
  const [importing, setImporting] = useState(false);

  useEffect(() => {
    if (clientId) loadAll();
  }, [clientId]);

  const loadAll = async () => {
    setLoading(true);
    try {
      const [e, l, f, m] = await Promise.all([
        apiFetch(`/catalog/entities?client_id=${clientId}`),
        apiFetch(`/catalog/links?client_id=${clientId}`),
        apiFetch(`/catalog/feedback?client_id=${clientId}&rating=down`),
        apiFetch(`/catalog/meanings?client_id=${clientId}`),
      ]);
      const ed = await e.json();
      const ld = await l.json();
      const fd = await f.json();
      setEntities(Array.isArray(ed) ? ed : []);
      setLinks(Array.isArray(ld) ? ld : []);
      setFeedback(Array.isArray(fd) ? fd : []);
      const md = await m.json();
      setMeanings(Array.isArray(md) ? md : []);
    } catch (err) {
      console.error('Failed to load catalog', err);
      toast.error('Could not load the catalog');
    } finally {
      setLoading(false);
    }
  };

  // ---------------------------------------------------------------- screens
  const patchEntity = async (id: number, body: Record<string, unknown>) => {
    const res = await apiFetch(`/catalog/entities/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
    if (!res.ok) {
      toast.error('Save failed');
      return;
    }
    const updated: Entity = await res.json();
    setEntities(prev => prev.map(x => (x.id === id ? updated : x)));
  };

  const startEdit = (e: Entity) => {
    setEditing(e);
    setEditName(e.name);
    setEditSynonyms((e.synonyms || []).join(', '));
    setEditDescription(e.description || '');
    setEditTable(e.primary_table || '');
  };

  const saveEdit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!editing) return;
    await patchEntity(editing.id, {
      name: editName.trim(),
      synonyms: editSynonyms.split(',').map(s => s.trim()).filter(Boolean),
      description: editDescription.trim() || null,
      primary_table: editTable.trim() || null,
      status: 'approved',
    });
    toast.success(`Saved and approved "${editName.trim()}"`);
    setEditing(null);
  };

  const approveHighConfidence = async () => {
    const res = await apiFetch(`/catalog/entities/approve-high-confidence?client_id=${clientId}`, { method: 'POST' });
    if (res.ok) {
      const { approved } = await res.json();
      toast.success(`Approved ${approved} high-confidence screen(s)`);
      loadAll();
    } else {
      toast.error('Bulk approve failed');
    }
  };

  // ---------------------------------------------------------------- links
  const patchLink = async (id: number, body: Record<string, unknown>) => {
    const res = await apiFetch(`/catalog/links/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
    if (!res.ok) {
      toast.error('Save failed');
      return;
    }
    const updated: CatalogLinkRow = await res.json();
    setLinks(prev => prev.map(x => (x.id === id ? updated : x)));
  };

  const saveLink = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!editingLink) return;
    await patchLink(editingLink.id, { parent_table: linkParent.trim() || null, display_column: linkDisplay.trim() || null });
    toast.success('Link saved and approved');
    setEditingLink(null);
  };

  // ---------------------------------------------------------------- wrong answers from users
  const markReviewed = async (id: number, status: 'new' | 'reviewed') => {
    const res = await apiFetch(`/catalog/feedback/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) });
    if (res.ok) setFeedback(prev => prev.map(x => (x.id === id ? { ...x, status } : x)));
    else toast.error('Save failed');
  };
  // Same question + same complaint = one card with a count, so repeats don't flood the list
  const feedbackGroups = useMemo(() => {
    const norm = (t: string | null) => (t || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    const groups = new Map<string, FeedbackRow[]>();
    feedback.filter(f => showReviewed || f.status === 'new').forEach(f => {
      // automatic reports: group by what the user typed, not by the rewritten question (its wording varies)
      const typed = (f.comment || '').match(/corrected it: "([^"]*)"/);
      const key = `${f.status}|${norm(f.question)}|${norm(typed ? typed[1] : f.comment)}`;
      groups.set(key, [...(groups.get(key) || []), f]);
    });
    return [...groups.values()].map(items => {
      const sorted = [...items].sort((a, b) => b.id - a.id);
      return { latest: sorted[0], items: sorted };
    }).sort((a, b) => b.latest.id - a.latest.id);
  }, [feedback, showReviewed]);
  const newFeedback = feedbackGroups.filter(g => g.latest.status === 'new').length;

  const forgetMeaning = async (phrase: string) => {
    const res = await apiFetch(`/catalog/meanings?client_id=${clientId}&phrase=${encodeURIComponent(phrase)}`, { method: 'DELETE' });
    if (res.ok) {
      setMeanings(prev => prev.filter(x => x.phrase !== phrase));
      toast.success(`Forgot "${phrase}". Amoeba will use its own best guess and offer the choices again.`);
    } else toast.error('Could not forget it');
  };

  // ---------------------------------------------------------------- try a phrase
  const tryPhrase = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!phrase.trim()) return;
    setTrying(true);
    setTryResult(null);
    try {
      const res = await apiFetch(`/catalog/resolve?client_id=${clientId}&q=${encodeURIComponent(phrase.trim())}`);
      setTryResult(await res.json());
    } catch {
      toast.error('Could not test the phrase');
    } finally {
      setTrying(false);
    }
  };

  // ---------------------------------------------------------------- import
  const readJson = (f: File) =>
    new Promise<any>((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => {
        try {
          resolve(JSON.parse(String(r.result)));
        } catch (e) {
          reject(new Error(`${f.name} is not valid JSON`));
        }
      };
      r.onerror = () => reject(new Error(`Could not read ${f.name}`));
      r.readAsText(f);
    });

  const doImport = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!labeledFile) return;
    setImporting(true);
    try {
      const labeled = await readJson(labeledFile);
      const relations = relationsFile ? await readJson(relationsFile) : null;
      const res = await apiFetch(`/catalog/import?client_id=${clientId}`, {
        method: 'POST',
        body: JSON.stringify({ labeled, relations, app_base: appBase.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Import failed');
      toast.success(`Imported: ${data.screens_added} new, ${data.screens_updated} updated screens; ${data.links_added} new links. Your edits were kept.`);
      setShowImport(false);
      setLabeledFile(null);
      setRelationsFile(null);
      loadAll();
    } catch (e: any) {
      toast.error(e.message || 'Import failed');
    } finally {
      setImporting(false);
    }
  };

  // ---------------------------------------------------------------- derived
  const counts = useMemo(() => {
    const c = { draft: 0, approved: 0, rejected: 0 };
    entities.forEach(e => {
      if (e.status in c) c[e.status as keyof typeof c] += 1;
    });
    return c;
  }, [entities]);

  const highDrafts = entities.filter(e => e.status === 'draft' && e.confidence === 'high').length;

  // Tables some screen reads. Links on other tables (mostly empty, unused ones) never affect Amoeba's answers.
  const usedTables = useMemo(() => {
    const t = new Set<string>();
    entities.filter(e => e.status !== 'rejected').forEach(e => {
      if (e.primary_table) t.add(e.primary_table);
      (e.related_tables || []).forEach(r => t.add(r));
    });
    return t;
  }, [entities]);
  const relevantLinks = useMemo(() => links.filter(l => usedTables.has(l.child_table)), [links, usedTables]);
  const linksToCheck = relevantLinks.filter(l => l.status === 'draft' && l.confidence !== 'high').length;

  const visibleEntities = useMemo(() => {
    const q = search.toLowerCase();
    return entities
      .filter(e => showFormsToo || e.kind !== 'form')
      .filter(e => statusFilter === 'all' || e.status === statusFilter)
      .filter(e =>
        !q ||
        e.name.toLowerCase().includes(q) ||
        (e.menu_path || '').toLowerCase().includes(q) ||
        (e.primary_table || '').toLowerCase().includes(q) ||
        (e.synonyms || []).some(s => s.toLowerCase().includes(q))
      );
  }, [entities, search, statusFilter, showFormsToo]);

  const visibleLinks = useMemo(() => {
    const q = search.toLowerCase();
    const rank = (l: CatalogLinkRow) => (l.status === 'draft' ? 0 : 1) * 10 + (l.confidence === 'low' ? 0 : l.confidence === 'medium' ? 1 : 2);
    return (allLinks ? links : relevantLinks)
      .filter(l => statusFilter === 'all' || l.status === statusFilter)
      .filter(l => !q || `${l.child_table}.${l.column} ${l.parent_table || ''}`.toLowerCase().includes(q))
      .sort((a, b) => rank(a) - rank(b));
  }, [links, relevantLinks, allLinks, search, statusFilter]);

  if (!clientId) {
    return <div className="p-8 text-center text-gray-500 font-black uppercase tracking-widest text-xs">Please select a client first.</div>;
  }

  return (
    <div className="max-w-7xl mx-auto space-y-6 pb-12">
      {/* Header */}
      <div className="flex flex-col md:flex-row justify-between items-start md:items-end gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-gray-900 flex items-center gap-3">
            <BookOpen className="w-8 h-8 p-1.5 bg-blue-100 text-blue-600 rounded-lg" />
            Screen Catalog
          </h1>
          <p className="text-gray-500 mt-1 max-w-2xl">
            Every screen of the client's app, in the users' own words, found automatically by crawling the app.
            Review it here: Amoeba uses this list for navigation, creating and updating records, and reports.
          </p>
        </div>
        <div className="flex flex-wrap md:flex-nowrap items-center gap-2 shrink-0">
          <button onClick={() => setShowImport(v => !v)}
            className="flex items-center gap-2 px-4 py-2 bg-white border border-gray-200 text-gray-700 rounded-lg hover:bg-gray-50 font-medium transition-colors">
            <Upload className="w-4 h-4" /> Import
          </button>
          <button onClick={approveHighConfidence} disabled={highDrafts === 0}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 font-medium transition-colors shadow-sm disabled:opacity-40 disabled:cursor-not-allowed"
            title="Approve every draft screen whose table the crawler was sure about">
            <Sparkles className="w-4 h-4" /> Approve all high-confidence ({highDrafts})
          </button>
          <button onClick={loadAll}
            className="flex items-center gap-2 px-4 py-2 bg-white border border-gray-200 text-gray-700 rounded-lg hover:bg-gray-50 font-medium transition-colors">
            <RefreshCcw className="w-4 h-4" /> Refresh
          </button>
        </div>
      </div>

      {/* Import */}
      {showImport && (
        <form onSubmit={doImport} className="bg-white p-6 rounded-xl border border-blue-200 shadow-md space-y-4">
          <h2 className="text-lg font-bold text-gray-800 flex items-center gap-2"><Upload className="w-5 h-5 text-blue-600" /> Import from the trace mapper</h2>
          <p className="text-sm text-gray-500">Files are in <code className="font-mono text-xs bg-gray-100 px-1 rounded">scripts/trace_mapper/out/</code>. Re-importing updates draft rows only; anything you edited, approved or rejected is kept.</p>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <label className="block">
              <span className="block text-xs font-bold text-gray-600 uppercase mb-1">catalog_labeled.json *</span>
              <input type="file" accept=".json,application/json" required onChange={e => setLabeledFile(e.target.files?.[0] || null)} className="text-sm" />
            </label>
            <label className="block">
              <span className="block text-xs font-bold text-gray-600 uppercase mb-1">relations.json</span>
              <input type="file" accept=".json,application/json" onChange={e => setRelationsFile(e.target.files?.[0] || null)} className="text-sm" />
            </label>
            <label className="block">
              <span className="block text-xs font-bold text-gray-600 uppercase mb-1">App base path *</span>
              <input type="text" required placeholder="/new-look/public/" value={appBase} onChange={e => setAppBase(e.target.value)}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 outline-none text-sm font-mono" />
              <span className="text-[11px] text-gray-400">Where the app's pages live; used to build the links Amoeba opens.</span>
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setShowImport(false)} className="px-4 py-2 text-gray-600 hover:bg-gray-100 rounded-lg text-sm">Cancel</button>
            <button type="submit" disabled={importing || !labeledFile}
              className="flex items-center gap-2 px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 text-sm font-medium disabled:opacity-50">
              {importing && <Loader2 className="w-4 h-4 animate-spin" />} Import
            </button>
          </div>
        </form>
      )}

      {/* Summary + try a phrase */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
          <div className="text-xs font-bold text-gray-500 uppercase mb-3">Screens</div>
          <div className="flex gap-6">
            <div><div className="text-2xl font-bold text-gray-900">{counts.draft}</div><div className="text-xs text-gray-500">to review</div></div>
            <div><div className="text-2xl font-bold text-green-600">{counts.approved}</div><div className="text-xs text-gray-500">approved</div></div>
            <div><div className="text-2xl font-bold text-red-500">{counts.rejected}</div><div className="text-xs text-gray-500">rejected</div></div>
            <div><div className="text-2xl font-bold text-gray-900">{linksToCheck}</div><div className="text-xs text-gray-500">links to check</div></div>
          </div>
        </div>
        <form onSubmit={tryPhrase} className="lg:col-span-2 bg-white p-5 rounded-xl border border-gray-200 shadow-sm">
          <div className="text-xs font-bold text-gray-500 uppercase mb-3 flex items-center gap-1.5"><Wand2 className="w-3.5 h-3.5" /> Try a phrase</div>
          <div className="flex gap-2">
            <input value={phrase} onChange={e => setPhrase(e.target.value)} placeholder='e.g. "open quotes", "show pending DC", "go to staff list"'
              className="flex-1 px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 outline-none text-sm" />
            <button type="submit" disabled={trying}
              className="flex items-center gap-2 px-4 py-2 bg-gray-900 text-white rounded-lg hover:bg-gray-800 text-sm font-medium disabled:opacity-50">
              {trying ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4" />} Test
            </button>
          </div>
          {tryResult && (
            <div className="mt-3 text-sm">
              {tryResult.opens
                ? <span>Amoeba would open <b>{tryResult.opens.name}</b> <code className="font-mono text-xs text-gray-500">{tryResult.opens.url}</code></span>
                : <span className="text-amber-700">Amoeba would not open a screen for this (not a navigation request, or nothing fits).</span>}
              {tryResult.shortlist?.length > 0 && <div className="text-xs text-gray-400 mt-1">Considered: {tryResult.shortlist.join(', ')}</div>}
            </div>
          )}
        </form>
      </div>

      {/* Tabs + filters */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div className="flex gap-1 bg-gray-100 p-1 rounded-lg w-fit">
          {(['screens', 'links', 'feedback', 'meanings'] as Tab[]).map(t => (
            <button key={t} onClick={() => setTab(t)}
              className={`px-4 py-1.5 rounded-md text-sm font-medium flex items-center gap-1.5 ${tab === t ? 'bg-white shadow-sm text-gray-900' : 'text-gray-500 hover:text-gray-700'}`}>
              {t === 'screens' ? <BookOpen className="w-4 h-4" /> : t === 'links' ? <Link2 className="w-4 h-4" /> : t === 'feedback' ? <ThumbsDown className="w-4 h-4" /> : <Brain className="w-4 h-4" />}
              {t === 'screens' ? `Screens (${entities.length})` : t === 'links' ? `Table links (${allLinks ? links.length : relevantLinks.length})`
                : t === 'feedback' ? <>Wrong answers {newFeedback > 0 && <span className="ml-1 px-1.5 rounded-full bg-red-600 text-white text-[11px]">{newFeedback}</span>}</>
                : `Learned meanings (${meanings.length})`}
            </button>
          ))}
        </div>
        <div className={`flex flex-wrap items-center gap-2 ${tab === 'feedback' || tab === 'meanings' ? 'hidden' : ''}`}>
          <select value={statusFilter} onChange={e => setStatusFilter(e.target.value as StatusFilter)}
            className="px-3 py-2 border border-gray-200 rounded-lg text-sm bg-white">
            <option value="all">All statuses</option>
            <option value="draft">To review</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
          </select>
          {tab === 'screens' ? (
            <label className="flex items-center gap-1.5 text-sm text-gray-600">
              <input type="checkbox" checked={showFormsToo} onChange={e => setShowFormsToo(e.target.checked)} /> Show create forms
            </label>
          ) : (
            <label className="flex items-center gap-1.5 text-sm text-gray-600" title="Off: only links of tables that screens use. Links on unused tables don't affect Amoeba.">
              <input type="checkbox" checked={allLinks} onChange={e => setAllLinks(e.target.checked)} /> Include unused tables
            </label>
          )}
          <div className="relative">
            <Search className="w-4 h-4 text-gray-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search..."
              className="pl-9 pr-3 py-2 border border-gray-200 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 outline-none w-56" />
          </div>
        </div>
      </div>

      {/* Edit screen */}
      {editing && (
        <form onSubmit={saveEdit} className="bg-white p-6 rounded-xl border border-blue-200 shadow-md space-y-4">
          <h2 className="text-lg font-bold text-gray-800">Edit "{editing.name}" <span className="text-sm font-normal text-gray-400 font-mono">{editing.url}</span></h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="block"><span className="block text-xs font-bold text-gray-600 uppercase mb-1">Name users know</span>
              <input value={editName} onChange={e => setEditName(e.target.value)} required className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm" /></label>
            <label className="block"><span className="block text-xs font-bold text-gray-600 uppercase mb-1">Data table</span>
              <input value={editTable} onChange={e => setEditTable(e.target.value)} className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm font-mono" /></label>
          </div>
          <label className="block"><span className="block text-xs font-bold text-gray-600 uppercase mb-1">Words users may say (comma separated)</span>
            <input value={editSynonyms} onChange={e => setEditSynonyms(e.target.value)} className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm" /></label>
          <label className="block"><span className="block text-xs font-bold text-gray-600 uppercase mb-1">Description</span>
            <input value={editDescription} onChange={e => setEditDescription(e.target.value)} className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm" /></label>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setEditing(null)} className="px-4 py-2 text-gray-600 hover:bg-gray-100 rounded-lg text-sm">Cancel</button>
            <button type="submit" className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 text-sm font-medium">Save & approve</button>
          </div>
        </form>
      )}

      {/* Edit link */}
      {editingLink && (
        <form onSubmit={saveLink} className="bg-white p-6 rounded-xl border border-blue-200 shadow-md space-y-4">
          <h2 className="text-lg font-bold text-gray-800">Edit link <span className="font-mono text-base">{editingLink.child_table}.{editingLink.column}</span></h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="block"><span className="block text-xs font-bold text-gray-600 uppercase mb-1">Points to table</span>
              <input value={linkParent} onChange={e => setLinkParent(e.target.value)} className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm font-mono" /></label>
            <label className="block"><span className="block text-xs font-bold text-gray-600 uppercase mb-1">Column users see (name)</span>
              <input value={linkDisplay} onChange={e => setLinkDisplay(e.target.value)} className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm font-mono" /></label>
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setEditingLink(null)} className="px-4 py-2 text-gray-600 hover:bg-gray-100 rounded-lg text-sm">Cancel</button>
            <button type="submit" className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 text-sm font-medium">Save & approve</button>
          </div>
        </form>
      )}

      {loading ? (
        <div className="p-12 flex justify-center"><Loader2 className="w-6 h-6 animate-spin text-gray-400" /></div>
      ) : tab === 'meanings' ? (
        <div className="space-y-3">
          <p className="text-sm text-gray-500 max-w-3xl">When the same words fit several screens ("pending invoices"), Amoeba answers with
            its best guess and offers the others as <b>Did you mean</b> buttons. When users pick the same screen
            {' '}{meanings[0]?.learn_after ?? 3} times in a row, that becomes the default for this client. <b>Forget</b> resets a phrase.</p>
          {meanings.length === 0 ? (
            <div className="bg-white p-12 rounded-xl border border-dashed border-gray-300 text-center text-gray-500">
              Nothing learned yet. Choices appear here once users click "Did you mean" in the chat.
            </div>
          ) : (
            <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-gray-50 text-left text-xs font-bold text-gray-500 uppercase">
                  <tr><th className="px-4 py-3">Users say</th><th className="px-4 py-3">They picked</th>
                      <th className="px-4 py-3">Default now</th><th className="px-4 py-3 text-right">Actions</th></tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {meanings.map(m => (
                    <tr key={m.phrase} className="hover:bg-gray-50">
                      <td className="px-4 py-3 font-semibold">"{m.phrase}"</td>
                      <td className="px-4 py-3 text-xs">{Object.entries(m.picks).map(([k, v]) => <div key={k}>{k}: {v}×</div>)}</td>
                      <td className="px-4 py-3">{m.learned_default ? badge(m.learned_default, 'green') : <span className="text-xs text-gray-400">not decided yet (Amoeba's best guess)</span>}</td>
                      <td className="px-4 py-3 text-right">
                        <button onClick={() => forgetMeaning(m.phrase)} className="px-3 py-1.5 rounded-lg border border-gray-200 text-xs font-medium hover:bg-gray-50">Forget</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ) : tab === 'feedback' ? (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <p className="text-sm text-gray-500 max-w-2xl">Answers users marked 👎 in the chat. Re-test the question with <b>Try a phrase</b>,
              fix the screen's words or table if needed, then mark it reviewed. Send general problems to your developer.</p>
            <label className="flex items-center gap-1.5 text-sm text-gray-600 shrink-0">
              <input type="checkbox" checked={showReviewed} onChange={e => setShowReviewed(e.target.checked)} /> Show reviewed
            </label>
          </div>
          {feedbackGroups.length === 0 ? (
            <div className="bg-white p-12 rounded-xl border border-dashed border-gray-300 text-center text-gray-500">
              No wrong answers reported{showReviewed ? '' : ' to review'}. 🎉
            </div>
          ) : feedbackGroups.map(({ latest: f, items }) => (
            <div key={f.id} className={`bg-white rounded-xl border shadow-sm p-4 ${f.status === 'new' ? 'border-red-200' : 'border-gray-200 opacity-70'}`}>
              <div className="flex justify-between gap-4">
                <div className="min-w-0 space-y-1.5">
                  <div className="text-xs text-gray-400 flex items-center gap-2">
                    {items.length > 1 && <span className="px-1.5 py-0.5 rounded bg-red-600 text-white font-bold">{items.length}×</span>}
                    {items.length > 1 ? `latest ${new Date(f.created_at).toLocaleString()}, first ${new Date(items[items.length - 1].created_at).toLocaleString()}`
                      : new Date(f.created_at).toLocaleString()}
                  </div>
                  <div className="text-sm"><span className="text-xs font-bold text-gray-500 uppercase mr-2">Asked</span>{f.question || '—'}</div>
                  <div className="text-sm text-gray-700"><span className="text-xs font-bold text-gray-500 uppercase mr-2">Amoeba said</span>{plain(f.answer).slice(0, 400)}{plain(f.answer).length > 400 ? '…' : ''}</div>
                  {f.comment && <div className="text-sm text-red-700"><span className="text-xs font-bold uppercase mr-2">User note</span>{f.comment}</div>}
                </div>
                <div className="flex flex-col gap-2 shrink-0">
                  <button onClick={() => { setPhrase(f.question); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                    className="px-3 py-1.5 rounded-lg border border-gray-200 text-xs font-medium hover:bg-gray-50">Try again</button>
                  <button onClick={() => items.forEach(x => markReviewed(x.id, f.status === 'new' ? 'reviewed' : 'new'))}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium ${f.status === 'new' ? 'bg-green-600 text-white hover:bg-green-700' : 'border border-gray-200 hover:bg-gray-50'}`}>
                    {f.status === 'new' ? 'Mark reviewed' : 'Reopen'}</button>
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : tab === 'screens' ? (
        entities.length === 0 ? (
          <div className="bg-white p-12 rounded-xl border border-dashed border-gray-300 text-center text-gray-500">
            No catalog yet. Run the trace mapper on the client's app, then use <b>Import</b>.
          </div>
        ) : (
          <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 text-left text-xs font-bold text-gray-500 uppercase">
                <tr>
                  <th className="px-4 py-3">Screen</th>
                  <th className="px-4 py-3">Users may say</th>
                  <th className="px-4 py-3">Data</th>
                  <th className="px-4 py-3">Confidence</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {visibleEntities.map(e => (
                  <tr key={e.id} className="hover:bg-gray-50 align-top">
                    <td className="px-4 py-3">
                      <div className="font-semibold text-gray-900">{e.name} {e.kind === 'form' && badge('add form', 'blue')}</div>
                      <div className="text-xs text-gray-400">{e.menu_path}</div>
                      <div className="text-[11px] text-gray-400 font-mono">{e.url}</div>
                    </td>
                    <td className="px-4 py-3 max-w-xs">
                      <div className="flex flex-wrap gap-1">
                        {(e.synonyms || []).slice(0, 8).map(s => <span key={s} className="px-1.5 py-0.5 bg-gray-100 text-gray-700 rounded text-xs">{s}</span>)}
                      </div>
                    </td>
                    <td className="px-4 py-3 max-w-xs">
                      <div className="font-mono text-xs text-gray-800">{e.primary_table || '—'}</div>
                      {e.stage && <div className="text-xs text-gray-500 mt-1">{e.stage}</div>}
                    </td>
                    <td className="px-4 py-3">{confidenceBadge(e.confidence)}</td>
                    <td className="px-4 py-3">{statusBadge(e.status)}{e.source === 'manual' && <div className="text-[11px] text-gray-400 mt-1">edited</div>}</td>
                    <td className="px-4 py-3">
                      <div className="flex justify-end gap-1">
                        {e.status !== 'approved' && (
                          <button onClick={() => patchEntity(e.id, { status: 'approved' })} title="Approve" className="p-1.5 text-green-600 hover:bg-green-50 rounded"><Check className="w-4 h-4" /></button>
                        )}
                        <button onClick={() => startEdit(e)} title="Edit" className="p-1.5 text-blue-600 hover:bg-blue-50 rounded"><Pencil className="w-4 h-4" /></button>
                        {e.status !== 'rejected' && (
                          <button onClick={() => patchEntity(e.id, { status: 'rejected' })} title="Reject: Amoeba will ignore this screen" className="p-1.5 text-red-500 hover:bg-red-50 rounded"><X className="w-4 h-4" /></button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {visibleEntities.length === 0 && <div className="p-8 text-center text-gray-400 text-sm">Nothing matches these filters.</div>}
          </div>
        )
      ) : (
        <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs font-bold text-gray-500 uppercase">
              <tr>
                <th className="px-4 py-3">Field</th>
                <th className="px-4 py-3">Points to</th>
                <th className="px-4 py-3">How we know</th>
                <th className="px-4 py-3">Confidence</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {visibleLinks.map(l => (
                <tr key={l.id} className="hover:bg-gray-50 align-top">
                  <td className="px-4 py-3 font-mono text-xs">{l.child_table}.<b>{l.column}</b></td>
                  <td className="px-4 py-3 text-xs">
                    {l.parent_table
                      ? <span className="font-mono">{l.parent_table} <span className="text-gray-400">(shows {l.display_column || 'name'})</span></span>
                      : l.choices
                        ? <span>Fixed choices: {Object.values(l.choices).slice(0, 5).join(', ')}{Object.keys(l.choices).length > 5 ? '…' : ''}</span>
                        : '—'}
                  </td>
                  <td className="px-4 py-3 text-xs text-gray-500 max-w-xs">{l.evidence}</td>
                  <td className="px-4 py-3">{confidenceBadge(l.confidence)}</td>
                  <td className="px-4 py-3">{statusBadge(l.status)}</td>
                  <td className="px-4 py-3">
                    <div className="flex justify-end gap-1">
                      {l.status !== 'approved' && (
                        <button onClick={() => patchLink(l.id, { status: 'approved' })} title="Approve" className="p-1.5 text-green-600 hover:bg-green-50 rounded"><Check className="w-4 h-4" /></button>
                      )}
                      {l.parent_table !== null && (
                        <button onClick={() => { setEditingLink(l); setLinkParent(l.parent_table || ''); setLinkDisplay(l.display_column || ''); }}
                          title="Edit" className="p-1.5 text-blue-600 hover:bg-blue-50 rounded"><Pencil className="w-4 h-4" /></button>
                      )}
                      {l.status !== 'rejected' && (
                        <button onClick={() => patchLink(l.id, { status: 'rejected' })} title="Reject: Amoeba will not use this link" className="p-1.5 text-red-500 hover:bg-red-50 rounded"><X className="w-4 h-4" /></button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {visibleLinks.length === 0 && <div className="p-8 text-center text-gray-400 text-sm">Nothing matches these filters.</div>}
        </div>
      )}
    </div>
  );
};

export default CatalogReviewPage;
