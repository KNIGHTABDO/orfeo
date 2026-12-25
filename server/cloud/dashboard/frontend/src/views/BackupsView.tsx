import React, { useEffect, useState } from 'react';
import { Archive, Download, Copy, Check, LogOut, Cloud } from 'lucide-react';
import { api } from '../api';
import { fmtBytes, fmtRelativeTime } from '../format';

interface BackupRun {
  id: number;
  filename: string;
  bytes: number;
  trigger_type: string;
  songs_count: number;
  playlists_count: number;
  created_at: number;
}

interface OverviewMeta {
  music_url: string;
  studio_url: string;
  navidrome_user: string;
}

interface OffsiteMeta {
  github_repo: string;
  github_configured: boolean;
  r2_endpoint: string;
  r2_bucket: string;
  r2_configured: boolean;
  last_offsite_status: string | null;
}

export function BackupsView({ onSignOut }: { onSignOut?: () => void }) {
  const [items, setItems] = useState<BackupRun[]>([]);
  const [meta, setMeta] = useState<OverviewMeta | null>(null);
  const [offsite, setOffsite] = useState<OffsiteMeta | null>(null);
  const [showOffsite, setShowOffsite] = useState(false);
  const [ghRepo, setGhRepo] = useState('KNIGHTABDO/orfeo-vault');
  const [ghToken, setGhToken] = useState('');
  const [r2Endpoint, setR2Endpoint] = useState('');
  const [r2Bucket, setR2Bucket] = useState('');
  const [r2Key, setR2Key] = useState('');
  const [r2Secret, setR2Secret] = useState('');
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const load = async () => {
    const [b, o, off] = await Promise.all([
      api<{ items: BackupRun[]; last_error: string | null }>('/api/backups'),
      api<OverviewMeta>('/api/overview'),
      api<OffsiteMeta>('/api/backups/offsite'),
    ]);
    setItems(b.items || []);
    if (b.last_error) setNotice({ kind: 'err', text: `Last backup failed. ${b.last_error}` });
    setMeta(o);
    setOffsite(off);
    setGhRepo(off.github_repo || 'KNIGHTABDO/orfeo-vault');
    setR2Endpoint(off.r2_endpoint || '');
    setR2Bucket(off.r2_bucket || '');
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const runNow = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const r = await api<{ filename: string; bytes: number; offsite?: string[] }>('/api/backups/run', {
        method: 'POST',
      });
      const extra = r.offsite?.length ? ` · ${r.offsite.join(' · ')}` : '';
      setNotice({ kind: 'ok', text: `Created ${r.filename} (${fmtBytes(r.bytes)})${extra}` });
      await load();
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
      await load().catch(() => {});
    } finally {
      setBusy(false);
    }
  };

  const saveOffsite = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setNotice(null);
    try {
      await api('/api/backups/offsite', {
        method: 'PUT',
        body: JSON.stringify({
          github_repo: ghRepo,
          github_token: ghToken || undefined,
          r2_endpoint: r2Endpoint,
          r2_bucket: r2Bucket,
          r2_access_key: r2Key || undefined,
          r2_secret_key: r2Secret || undefined,
        }),
      });
      setGhToken('');
      setR2Key('');
      setR2Secret('');
      setNotice({ kind: 'ok', text: 'Offsite vault configuration saved.' });
      await load();
    } catch (err) {
      setNotice({ kind: 'err', text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const copyServer = async () => {
    if (!meta) return;
    await navigator.clipboard.writeText(meta.music_url);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="page-wrap">
      <div className="page-head">
        <div>
          <h1 className="page-title">Backups</h1>
          <p className="page-sub">WAL-safe database, manifest, and offsite vault snapshots</p>
        </div>
        <div className="actions-row">
          <button className="btn" onClick={() => setShowOffsite((v) => !v)}>
            <Cloud size={14} />
            Offsite Vault
          </button>
          {onSignOut && (
            <button className="btn mobile-signout" onClick={onSignOut}>
              <LogOut size={14} />
              Sign Out
            </button>
          )}
          <button className="btn btn-primary" onClick={runNow} disabled={busy}>
            <Archive size={14} />
            {busy ? 'Creating…' : 'Create Snapshot'}
          </button>
        </div>
      </div>

      {notice && (
        <div className={`notice-bar ${notice.kind}`}>
          <span>{notice.text}</span>
          <button className="btn btn-quiet btn-sm" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      )}

      {showOffsite && (
        <form className="section" onSubmit={saveOffsite}>
          <div className="section-head">
            <h2 className="section-title">Offsite Sync</h2>
            <span className="row-meta">
              GitHub: {offsite?.github_configured ? 'Active' : 'Off'} · R2: {offsite?.r2_configured ? 'Active' : 'Off'}
            </span>
          </div>
          <div className="split-grid">
            <div>
              <label className="auth-label">GitHub Private Vault Repo</label>
              <input className="input" value={ghRepo} onChange={(e) => setGhRepo(e.target.value)} />
              <label className="auth-label" style={{ marginTop: 12 }}>
                GitHub Token (leave blank to keep)
              </label>
              <input
                className="input"
                type="password"
                placeholder={offsite?.github_configured ? 'Saved' : 'github_pat_...'}
                value={ghToken}
                onChange={(e) => setGhToken(e.target.value)}
              />
            </div>
            <div>
              <label className="auth-label">Cloudflare R2 Endpoint URL</label>
              <input
                className="input"
                placeholder="https://<account>.r2.cloudflarestorage.com"
                value={r2Endpoint}
                onChange={(e) => setR2Endpoint(e.target.value)}
              />
              <label className="auth-label" style={{ marginTop: 12 }}>
                R2 Bucket Name
              </label>
              <input
                className="input"
                placeholder="orfeo-backups"
                value={r2Bucket}
                onChange={(e) => setR2Bucket(e.target.value)}
              />
              <div className="inline-form" style={{ marginTop: 12 }}>
                <input
                  className="input"
                  type="password"
                  placeholder={offsite?.r2_configured ? 'Access Key Saved' : 'Access Key ID'}
                  value={r2Key}
                  onChange={(e) => setR2Key(e.target.value)}
                />
                <input
                  className="input"
                  type="password"
                  placeholder={offsite?.r2_configured ? 'Secret Key Saved' : 'Secret Access Key'}
                  value={r2Secret}
                  onChange={(e) => setR2Secret(e.target.value)}
                />
              </div>
            </div>
          </div>
          {offsite?.last_offsite_status && (
            <div className="row-meta mono" style={{ marginTop: 12 }}>
              Last sync: {offsite.last_offsite_status}
            </div>
          )}
          <div style={{ marginTop: 16 }}>
            <button className="btn btn-primary" type="submit" disabled={busy}>
              Save Offsite Config
            </button>
          </div>
        </form>
      )}

      {meta && (
        <div className="section">
          <div className="section-head">
            <h2 className="section-title">iOS App Connection</h2>
          </div>
          <div className="kv-row">
            <span className="kv-key">Server Address</span>
            <div className="actions-row">
              <span className="mono">{meta.music_url}</span>
              <button className="btn btn-quiet btn-sm" onClick={copyServer} aria-label="Copy server URL">
                {copied ? <Check size={13} /> : <Copy size={13} />}
              </button>
            </div>
          </div>
          <div className="kv-row">
            <span className="kv-key">Username</span>
            <span className="kv-val mono">{meta.navidrome_user}</span>
          </div>
        </div>
      )}

      <div className="section">
        <div className="section-head">
          <h2 className="section-title">Snapshots</h2>
        </div>
        <div className="list-surface">
          {items.length === 0 ? (
            <div className="empty-state">No snapshots yet. Click Create Snapshot above.</div>
          ) : (
            items.map((b) => (
              <div className="list-row" key={b.id}>
                <div className="row-text">
                  <div className="row-title mono">{b.filename}</div>
                  <div className="row-meta mono">
                    {fmtBytes(b.bytes)} · {b.songs_count} songs · {b.playlists_count} playlists · {b.trigger_type} · {fmtRelativeTime(b.created_at)}
                  </div>
                </div>
                <a className="btn btn-sm" href={`/api/backups/${encodeURIComponent(b.filename)}/download`}>
                  <Download size={13} />
                  Download
                </a>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
