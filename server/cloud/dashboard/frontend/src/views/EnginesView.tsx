import React, { useEffect, useState } from 'react';
import { Copy, Check, KeyRound } from 'lucide-react';
import { api } from '../api';

interface AutoMixRes {
  online: boolean;
  shazam_ready: boolean;
  status: Record<string, unknown> | null;
  batch_token: string | null;
  colab_endpoint: string | null;
}

interface ArtworkRes {
  online: boolean;
  status: Record<string, unknown> | null;
  settings: Record<string, unknown> | null;
  jobs: unknown[];
}

export function EnginesView() {
  const [am, setAm] = useState<AutoMixRes | null>(null);
  const [aw, setAw] = useState<ArtworkRes | null>(null);
  const [pairCode, setPairCode] = useState('');
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const load = async () => {
    const [a, w] = await Promise.all([
      api<AutoMixRes>('/api/engines/automix').catch(() => null),
      api<ArtworkRes>('/api/engines/artwork').catch(() => null),
    ]);
    if (a) setAm(a);
    if (w) setAw(w);
  };

  useEffect(() => {
    load();
  }, []);

  const rotateToken = async () => {
    try {
      await api('/api/engines/automix/batch-token', { method: 'POST' });
      setNotice({ kind: 'ok', text: 'Colab batch token rotated.' });
      await load();
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  const toggleSetting = async (key: string) => {
    if (!aw?.settings) return;
    const nextVal = !Boolean(aw.settings[key]);
    try {
      await api('/api/engines/artwork/settings', {
        method: 'PUT',
        body: JSON.stringify({ updates: { [key]: nextVal } }),
      });
      await load();
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  const approvePair = async () => {
    if (!pairCode.trim()) return;
    try {
      await api('/api/engines/artwork/pair-approve', {
        method: 'POST',
        body: JSON.stringify({ code: pairCode.trim() }),
      });
      setPairCode('');
      setNotice({ kind: 'ok', text: 'Colab renderer paired.' });
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  const copyColab = async () => {
    if (!am?.colab_endpoint) return;
    await navigator.clipboard.writeText(`python colab_worker.py ${am.colab_endpoint}`);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="page-wrap">
      <div className="page-head">
        <div>
          <h1 className="page-title">Engines</h1>
          <p className="page-sub">AutoMix analysis, Shazam recognition, and Animated Artwork factory</p>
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

      <div className="split-grid">
        <div className="section">
          <div className="section-head">
            <h2 className="section-title">AutoMix</h2>
            <span className="row-meta" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span className={`status-dot ${am?.online ? 'ok' : 'err'}`} />
              {am?.online ? 'Online' : 'Offline'}
            </span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Analysed Tracks</span>
            <span className="kv-val mono">
              {am?.status
                ? `${(am.status as { analysed?: number }).analysed ?? 0} / ${(am.status as { tracks?: number }).tracks ?? 0}`
                : '—'}
            </span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Shazam Recognition</span>
            <span className="kv-val">{am?.shazam_ready ? 'Ready' : 'Unavailable'}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Colab Batch Token</span>
            <button className="btn btn-sm" onClick={rotateToken}>
              <KeyRound size={12} />
              {am?.batch_token ? 'Rotate' : 'Generate'}
            </button>
          </div>
          {am?.colab_endpoint && (
            <div style={{ marginTop: 14 }}>
              <div className="code-line">
                <span>python colab_worker.py {am.colab_endpoint}</span>
                <button className="btn btn-quiet btn-sm" onClick={copyColab} aria-label="Copy Colab command">
                  {copied ? <Check size={13} /> : <Copy size={13} />}
                </button>
              </div>
            </div>
          )}
        </div>

        <div className="section">
          <div className="section-head">
            <h2 className="section-title">Artwork Factory</h2>
            <span className="row-meta" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span className={`status-dot ${aw?.online ? 'ok' : 'err'}`} />
              {aw?.online ? 'Online' : 'Offline'}
            </span>
          </div>
          {(['autoscan', 'autoPublish', 'director', 'critic'] as const).map((key) => {
            const on = Boolean(aw?.settings?.[key]);
            return (
              <div className="kv-row" key={key}>
                <span className="kv-key">{key}</span>
                <button
                  className={`toggle ${on ? 'on' : ''}`}
                  onClick={() => toggleSetting(key)}
                  disabled={!aw?.settings}
                  aria-label={`Toggle ${key}`}
                >
                  <span className="toggle-thumb" />
                </button>
              </div>
            );
          })}
          <div className="kv-row">
            <span className="kv-key">Renderer</span>
            <span className="kv-val mono">{String(aw?.settings?.renderer ?? 'colab')}</span>
          </div>
          <div className="inline-form" style={{ marginTop: 14 }}>
            <input
              className="input"
              placeholder="Colab pairing code…"
              value={pairCode}
              onChange={(e) => setPairCode(e.target.value)}
            />
            <button className="btn" onClick={approvePair} disabled={!pairCode.trim()}>
              Approve
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
