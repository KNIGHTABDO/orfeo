import React, { useEffect, useState } from 'react';
import {
  Activity,
  Download,
  History,
  Disc3,
  SlidersHorizontal,
  Archive,
  LogOut,
} from 'lucide-react';
import { api } from './api';
import { LogsDrawer } from './components/LogsDrawer';
import { OverviewView } from './views/OverviewView';
import { ImportView } from './views/ImportView';
import { RecoveryView } from './views/RecoveryView';
import { LibraryView } from './views/LibraryView';
import { EnginesView } from './views/EnginesView';
import { BackupsView } from './views/BackupsView';

type TabKey = 'overview' | 'import' | 'recovery' | 'library' | 'engines' | 'backups';

const NAV_ITEMS: { key: TabKey; label: string; icon: React.ComponentType<{ size?: number }> }[] = [
  { key: 'overview', label: 'Overview', icon: Activity },
  { key: 'import', label: 'Import', icon: Download },
  { key: 'recovery', label: 'Recovery', icon: History },
  { key: 'library', label: 'Library', icon: Disc3 },
  { key: 'engines', label: 'Engines', icon: SlidersHorizontal },
  { key: 'backups', label: 'Backups', icon: Archive },
];

export function App() {
  const [authState, setAuthState] = useState<'loading' | 'out' | 'in'>('loading');
  const [password, setPassword] = useState('');
  const [authErr, setAuthErr] = useState<string | null>(null);
  const [tab, setTab] = useState<TabKey>('overview');
  const [logContainer, setLogContainer] = useState<string | null>(null);

  useEffect(() => {
    api<{ authenticated: boolean }>('/api/auth/me')
      .then((d) => setAuthState(d.authenticated ? 'in' : 'out'))
      .catch(() => setAuthState('out'));
  }, []);

  const signIn = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthErr(null);
    try {
      await api('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ password }),
      });
      setPassword('');
      setAuthState('in');
    } catch (err) {
      setAuthErr((err as Error).message);
    }
  };

  const signOut = async () => {
    await api('/api/auth/logout', { method: 'POST' });
    setAuthState('out');
  };

  if (authState === 'loading') {
    return <div className="auth-screen" />;
  }

  if (authState === 'out') {
    return (
      <div className="auth-screen">
        <form className="auth-panel" onSubmit={signIn}>
          <div className="auth-mark">
            <span className="brand-dot" />
            <span className="auth-title">Orfeo Studio</span>
          </div>
          <label className="auth-label" htmlFor="studio-pw">
            Passphrase
          </label>
          <input
            id="studio-pw"
            className="input"
            type="password"
            autoComplete="current-password"
            autoFocus
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Enter dashboard password"
          />
          {authErr && <div className="auth-error">{authErr}</div>}
          <button
            className="btn btn-primary"
            type="submit"
            style={{ width: '100%', marginTop: 18 }}
            disabled={!password}
          >
            Sign In
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <span className="brand-dot" />
          <span>Orfeo Studio</span>
        </div>
        <nav className="nav-list" aria-label="Main navigation">
          {NAV_ITEMS.map(({ key, label, icon: Icon }) => (
            <button
              key={key}
              className={`nav-btn ${tab === key ? 'active' : ''}`}
              onClick={() => setTab(key)}
            >
              <Icon size={16} />
              <span>{label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-footer">
          <button className="nav-btn" onClick={signOut}>
            <LogOut size={15} />
            <span>Sign Out</span>
          </button>
        </div>
      </aside>

      <main className="main-area">
        {tab === 'overview' && <OverviewView onOpenLogs={setLogContainer} />}
        {tab === 'import' && <ImportView />}
        {tab === 'recovery' && <RecoveryView />}
        {tab === 'library' && <LibraryView />}
        {tab === 'engines' && <EnginesView />}
        {tab === 'backups' && <BackupsView onSignOut={signOut} />}
      </main>

      <nav className="mobile-nav" aria-label="Mobile navigation">
        {NAV_ITEMS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            className={`mobile-nav-btn ${tab === key ? 'active' : ''}`}
            onClick={() => setTab(key)}
          >
            <Icon size={18} />
            <span>{label}</span>
          </button>
        ))}
      </nav>

      <LogsDrawer container={logContainer} onClose={() => setLogContainer(null)} />
    </div>
  );
}
