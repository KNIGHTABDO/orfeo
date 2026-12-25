import React, { useEffect, useRef, useState } from 'react';
import { Upload, RefreshCw, Trash2, KeyRound } from 'lucide-react';
import { api } from '../api';
import { fmtRelativeTime } from '../format';

interface ImportJob {
  id: number;
  kind: string;
  source: string;
  title: string | null;
  artist: string | null;
  status: string;
  progress_note: string | null;
  output_path: string | null;
  error: string | null;
  created_at: number;
}

export function ImportView() {
  const [query, setQuery] = useState('');
  const [jobs, setJobs] = useState<ImportJob[]>([]);
  const [ytdlp, setYtdlp] = useState('');
  const [hasCookies, setHasCookies] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [showTools, setShowTools] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const cookiesRef = useRef<HTMLInputElement>(null);

  const load = async () => {
    try {
      const data = await api<{ items: ImportJob[]; ytdlp_version: string; has_cookies: boolean }>('/api/import/jobs');
      setJobs(data.items || []);
      setYtdlp(data.ytdlp_version || '');
      setHasCookies(Boolean(data.has_cookies));
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  useEffect(() => {
    load();
    const id = window.setInterval(load, 4000);
    return () => window.clearInterval(id);
  }, []);

  const submitQuery = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    setNotice(null);
    try {
      await api('/api/import/enqueue', {
        method: 'POST',
        body: JSON.stringify({ query: query.trim() }),
      });
      setQuery('');
      setNotice({ kind: 'ok', text: 'Added to import queue.' });
      await load();
    } catch (err) {
      setNotice({ kind: 'err', text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const uploadFiles = async (files: FileList | null) => {
    if (!files || !files.length) return;
    setBusy(true);
    setNotice(null);
    try {
      const fd = new FormData();
      Array.from(files).forEach((f) => fd.append('files', f));
      const res = await api<{ uploaded: { filename: string }[]; skipped: string[] }>('/api/import/upload', {
        method: 'POST',
        body: fd,
      });
      const kept = res.skipped.length ? ` Already there, not replaced: ${res.skipped.join(', ')}.` : '';
      setNotice({ kind: 'ok', text: `Uploaded ${res.uploaded.length} file(s). Scan triggered.${kept}` });
      await load();
    } catch (err) {
      setNotice({ kind: 'err', text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const uploadCookies = async (files: FileList | null) => {
    if (!files || !files[0]) return;
    const fd = new FormData();
    fd.append('file', files[0]);
    try {
      await api('/api/import/cookies', { method: 'POST', body: fd });
      setNotice({ kind: 'ok', text: 'YouTube cookies.txt saved.' });
      await load();
    } catch (err) {
      setNotice({ kind: 'err', text: (err as Error).message });
    }
  };

  const clearCookies = async () => {
    await api('/api/import/cookies', { method: 'DELETE' });
    setNotice({ kind: 'ok', text: 'Cookies removed.' });
    await load();
  };

  const updateYtdlp = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const r = await api<{ version: string }>('/api/import/update-ytdlp', { method: 'POST' });
      setNotice({ kind: 'ok', text: `yt-dlp updated to ${r.version}.` });
      await load();
    } catch (err) {
      setNotice({ kind: 'err', text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const retry = async (id: number) => {
    await api(`/api/import/jobs/${id}/retry`, { method: 'POST' });
    await load();
  };

  const remove = async (id: number) => {
    await api(`/api/import/jobs/${id}`, { method: 'DELETE' });
    await load();
  };

  return (
    <div className="page-wrap">
      <div className="page-head">
        <div>
          <h1 className="page-title">Import</h1>
          <p className="page-sub">YouTube URL, track search, or direct audio upload</p>
        </div>
        <button className="btn" onClick={() => setShowTools((v) => !v)}>
          <KeyRound size={14} />
          YouTube Maintenance
        </button>
      </div>

      {notice && (
        <div className={`notice-bar ${notice.kind}`}>
          <span>{notice.text}</span>
          <button className="btn btn-quiet btn-sm" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      )}

      {showTools && (
        <div className="section">
          <div className="kv-row">
            <span className="kv-key">yt-dlp version</span>
            <div className="actions-row">
              <span className="mono">{ytdlp || '—'}</span>
              <button className="btn btn-sm" onClick={updateYtdlp} disabled={busy}>
                Update
              </button>
            </div>
          </div>
          <div className="kv-row">
            <span className="kv-key">YouTube Cookies (cookies.txt)</span>
            <div className="actions-row">
              <span className="row-meta">{hasCookies ? 'Configured' : 'Not uploaded'}</span>
              <input
                ref={cookiesRef}
                type="file"
                accept=".txt"
                hidden
                onChange={(e) => uploadCookies(e.target.files)}
              />
              <button className="btn btn-sm" onClick={() => cookiesRef.current?.click()}>
                Upload
              </button>
              {hasCookies && (
                <button className="btn btn-quiet btn-sm" onClick={clearCookies}>
                  Clear
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      <div className="section">
        <form className="inline-form" onSubmit={submitQuery}>
          <input
            className="input"
            placeholder="Paste YouTube / Music link or search 'Artist - Title'…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button className="btn btn-primary" type="submit" disabled={busy || !query.trim()}>
            Queue Track
          </button>
        </form>

        <div
          className={`dropzone ${dragging ? 'dragging' : ''}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            uploadFiles(e.dataTransfer.files);
          }}
        >
          <input
            ref={fileRef}
            type="file"
            accept=".mp3,.m4a,.flac,.wav,.ogg,.opus,.aac"
            multiple
            hidden
            onChange={(e) => uploadFiles(e.target.files)}
          />
          <Upload size={18} style={{ marginBottom: 8, opacity: 0.7 }} />
          <div>Drop audio files here, or</div>
          <button
            className="btn btn-sm"
            style={{ marginTop: 10 }}
            onClick={() => fileRef.current?.click()}
            disabled={busy}
          >
            Choose Files
          </button>
        </div>
      </div>

      <div className="section">
        <div className="section-head">
          <h2 className="section-title">Queue</h2>
        </div>
        <div className="list-surface">
          {jobs.length === 0 ? (
            <div className="empty-state">No import jobs yet.</div>
          ) : (
            jobs.map((j) => {
              const dot = j.status === 'done' ? 'ok' : j.status === 'failed' ? 'err' : j.status === 'running' ? 'warn' : '';
              return (
                <div className="list-row" key={j.id}>
                  <div className="row-main">
                    <span className={`status-dot ${dot}`} />
                    <div className="row-text">
                      <div className="row-title">
                        {j.artist && j.title ? `${j.artist} — ${j.title}` : j.source}
                      </div>
                      <div className="row-meta">
                        {j.error ? j.error : `${j.progress_note || j.status} · ${fmtRelativeTime(j.created_at)}`}
                      </div>
                    </div>
                  </div>
                  <div className="actions-row">
                    {j.status === 'failed' && (
                      <button className="btn btn-sm" onClick={() => retry(j.id)}>
                        <RefreshCw size={12} />
                        Retry
                      </button>
                    )}
                    <button className="btn btn-quiet btn-sm" onClick={() => remove(j.id)} aria-label="Remove job">
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
