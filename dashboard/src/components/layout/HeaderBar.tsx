import React, { useState, useRef, useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import {
  Sparkles,
  Building2,
  Cloud,
  Activity,
  ChevronDown,
  Check,
  ExternalLink,
} from 'lucide-react';
import { useWorkspaceStore, PERSONAS, switchToLocalEngine } from '../../store/workspaceStore';
import { DataSourcePill } from './DataSourcePill';

export const HeaderBar: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const {
    mode,
    setMode,
    runtimeTarget,
    localEngineDetected,
    localEngineUrl,
    setRuntimeTarget,
    persona,
    setPersona,
    tenant,
    openOnboardingModal,
    openTour,
  } = useWorkspaceStore();

  const [isUserDropdownOpen, setIsUserDropdownOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  const isPipelinePage = location.pathname === '/pipeline';

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsUserDropdownOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  return (
    <header className="w-full bg-paper border-b border-ink-border/60 px-6 h-14 flex items-center justify-between gap-3 select-none flex-shrink-0 z-20 whitespace-nowrap min-w-0">
      {/* Left: Mode Switcher */}
      <div className="flex items-center gap-3 min-w-0">
        <div className="p-0.5 bg-mist/90 border border-ink-border/80 rounded-control flex items-center shadow-xs">
          <button
            type="button"
            onClick={() => setMode('sandbox')}
            title="Guided sample scenario with pre-seeded data"
            aria-pressed={mode === 'sandbox'}
            className={`px-3 py-1.5 rounded-control text-xs font-semibold transition-all flex items-center gap-1.5 ${
              mode === 'sandbox'
                ? 'bg-paper text-peacock shadow-xs border border-ink-border/60'
                : 'text-ink-muted hover:text-ink'
            }`}
          >
            <Sparkles className="w-3.5 h-3.5 text-peacock" />
            <span>Demo sandbox</span>
          </button>

          <button
            type="button"
            onClick={() => {
              setMode('startup');
              if (tenant.status !== 'ACTIVE') {
                openOnboardingModal();
              }
            }}
            title="Your own scans: Terraform folders, GitHub repos, plan.json or read-only AWS"
            aria-pressed={mode === 'startup'}
            className={`px-3 py-1.5 rounded-control text-xs font-semibold transition-all flex items-center gap-1.5 ${
              mode === 'startup'
                ? 'bg-paper text-copper shadow-xs border border-ink-border/60'
                : 'text-ink-muted hover:text-ink'
            }`}
          >
            <Building2 className="w-3.5 h-3.5 text-copper" />
            <span>My workspace</span>
          </button>
        </div>

        {/* Active Context & Hybrid Runtime Badge */}
        <div className="hidden lg:flex items-center gap-2 text-xs min-w-0">
          {runtimeTarget === 'local' ? (
            <button
              type="button"
              onClick={() => setRuntimeTarget('cloud')}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-forest/10 border border-forest/30 rounded-full text-[11px] font-semibold text-forest hover:bg-forest/15 transition-colors"
              title={`Connected to the ARGUS local engine at ${localEngineUrl.replace(/^https?:\/\//, '')}. Scans, models and fixes run on this device; nothing leaves it. Click to switch to the cloud showcase.`}
            >
              <span className="w-1.5 h-1.5 rounded-full bg-forest" />
              <span>Local engine</span>
              <span className="hidden 2xl:inline font-mono font-normal text-forest/80">{localEngineUrl.replace(/^https?:\/\//, '')}</span>
            </button>
          ) : localEngineDetected ? (
            <button
              type="button"
              onClick={switchToLocalEngine}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-forest/15 border border-forest/40 rounded-full text-[11px] font-semibold text-forest hover:bg-forest/20 transition-colors"
              title={`ARGUS local engine detected at ${localEngineUrl.replace(/^https?:\/\//, '')}. Click to use live local data.`}
            >
              <span className="w-1.5 h-1.5 rounded-full bg-forest animate-ping" />
              <span>Use local engine</span>
            </button>
          ) : mode === 'sandbox' ? (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-saffron/10 border border-saffron/25 rounded-full text-[11px] font-medium text-ink">
              <span className="w-1.5 h-1.5 rounded-full bg-saffron animate-pulse" />
              <span>Cloud showcase</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-forest/10 border border-forest/20 rounded-full text-[11px] font-medium text-forest">
              <span className="w-1.5 h-1.5 rounded-full bg-forest" />
              <span className="font-semibold">{tenant.orgName}</span>
              <span className="hidden 2xl:inline text-ink-muted font-mono">({tenant.awsAccountId} • {tenant.region})</span>
            </span>
          )}
        </div>
      </div>

      {/* Right Controls */}
      <div className="flex items-center gap-2 flex-shrink-0">
        {/* Interactive Tour Launcher */}
        <button
          type="button"
          onClick={openTour}
          className="px-2.5 py-1 text-xs font-semibold text-peacock bg-peacock/10 border border-peacock/30 hover:bg-peacock/15 rounded-control transition-colors flex items-center gap-1.5"
          title="Guided tour of the console"
          aria-label="Start the guided tour"
        >
          <Sparkles className="w-3.5 h-3.5" />
          <span className="hidden 2xl:inline">Tour</span>
        </button>

        {/* Connect Startup AWS / Local Scan button */}
        <button
          type="button"
          onClick={openOnboardingModal}
          className="px-3 py-1.5 text-xs font-semibold text-paper bg-ink hover:bg-ink/90 rounded-control transition-colors flex items-center gap-1.5"
          title="Scan a Terraform folder, GitHub repo, plan.json or a read-only AWS account"
        >
          <Cloud className="w-3.5 h-3.5" />
          <span className="hidden md:inline">
            {runtimeTarget === 'local' ? 'New scan' : 'Connect AWS'}
          </span>
        </button>

        {/* Quick Link to Pipeline Visualizer */}
        {!isPipelinePage && (
          <button
            type="button"
            onClick={() => navigate('/pipeline')}
            className="px-2.5 py-1.5 text-xs font-semibold bg-peacock/10 text-peacock border border-peacock/25 rounded-control hover:bg-peacock/20 transition-colors flex items-center gap-1.5"
            title="Watch the end-to-end pipeline: scan, graph, plan, privacy airlock, fix, gate"
          >
            <Activity className="w-3.5 h-3.5" />
            <span className="hidden xl:inline">Pipeline</span>
          </button>
        )}

        {/* Data-source pill: live scan / sample / showcase / offline demo data */}
        <DataSourcePill />

        {/* User Persona Dropdown */}
        <div className="relative pl-1 border-l border-ink-border/60" ref={dropdownRef}>
          <button
            type="button"
            onClick={() => setIsUserDropdownOpen(!isUserDropdownOpen)}
            className="flex items-center gap-2 p-1 hover:bg-mist/70 rounded-control transition-colors cursor-pointer text-left"
            aria-expanded={isUserDropdownOpen}
            aria-label={`Persona: ${persona.name}`}
          >
            <div className={`w-7 h-7 rounded-full flex items-center justify-center text-[11px] font-bold border ${
              persona.id === 'guest'
                ? 'bg-peacock/15 text-peacock border-peacock/30'
                : 'bg-copper/15 text-copper border-copper/30'
            }`}>
              {persona.initials}
            </div>
            <div className="hidden 2xl:block leading-tight">
              <p className="font-semibold text-xs text-ink">{persona.name}</p>
              <p className="text-[10px] text-ink-muted truncate max-w-[130px]">{persona.title}</p>
            </div>
            <ChevronDown className="w-3 h-3 text-ink-muted" />
          </button>

          {/* Dropdown Menu */}
          {isUserDropdownOpen && (
            <div className="absolute right-0 mt-2 w-64 bg-paper border border-ink-border shadow-xl rounded-xl py-2 z-50 animate-fade-in text-xs">
              <div className="px-3 py-1.5 border-b border-ink-border/50 text-[11px] text-ink-muted">
                <span className="font-semibold text-ink uppercase tracking-wider text-[10px]">View as</span>
              </div>

              {/* Persona 1: Guest (sample workspace) */}
              <button
                type="button"
                onClick={() => {
                  setPersona('guest');
                  setIsUserDropdownOpen(false);
                }}
                className={`w-full px-3 py-2 flex items-center justify-between text-left hover:bg-mist/80 transition-colors ${
                  persona.id === 'guest' ? 'bg-peacock/5 text-peacock font-semibold' : 'text-ink'
                }`}
              >
                <div className="flex items-center gap-2.5">
                  <div className="w-6 h-6 rounded-full bg-peacock/15 text-peacock flex items-center justify-center text-[10px] font-bold">
                    {PERSONAS.guest.initials}
                  </div>
                  <div>
                    <p className="text-xs font-semibold text-ink">{PERSONAS.guest.name}</p>
                    <p className="text-[10px] text-ink-muted">{PERSONAS.guest.org}</p>
                  </div>
                </div>
                {persona.id === 'guest' && <Check className="w-3.5 h-3.5 text-peacock" />}
              </button>

              {/* Persona 2: Your workspace */}
              <button
                type="button"
                onClick={() => {
                  setPersona('startup_ciso');
                  setIsUserDropdownOpen(false);
                }}
                className={`w-full px-3 py-2 flex items-center justify-between text-left hover:bg-mist/80 transition-colors ${
                  persona.id === 'startup_ciso' ? 'bg-copper/5 text-copper font-semibold' : 'text-ink'
                }`}
              >
                <div className="flex items-center gap-2.5">
                  <div className="w-6 h-6 rounded-full bg-copper/15 text-copper flex items-center justify-center text-[10px] font-bold">
                    {PERSONAS.startup_ciso.initials}
                  </div>
                  <div>
                    <p className="text-xs font-semibold text-ink">{PERSONAS.startup_ciso.name}</p>
                    <p className="text-[10px] text-ink-muted">{PERSONAS.startup_ciso.org}</p>
                  </div>
                </div>
                {persona.id === 'startup_ciso' && <Check className="w-3.5 h-3.5 text-copper" />}
              </button>

              <div className="my-1 border-t border-ink-border/50" />

              {/* Action: Connect Custom Startup */}
              <button
                type="button"
                onClick={() => {
                  setIsUserDropdownOpen(false);
                  openOnboardingModal();
                }}
                className="w-full px-3 py-1.5 flex items-center gap-2 text-ink-muted hover:text-ink hover:bg-mist text-left text-xs"
              >
                <ExternalLink className="w-3.5 h-3.5 text-peacock" />
                <span>Connect a source…</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
};

