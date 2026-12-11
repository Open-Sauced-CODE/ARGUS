import React, { useRef, useEffect, useState, useCallback, useMemo } from 'react';
import { iamNodes, iamEdges, iamRem, NodeKind, EdgeType } from '../../types';
import { Plus, Minus, Maximize, Scissors } from 'lucide-react';

interface AttackGraphCanvasProps {
  nodes: iamNodes[];
  edges: iamEdges[];
  interdiction?: iamRem;
  selectedId?: string | null;
  onSelect?: (id: string | null) => void;
  compact?: boolean;
  className?: string;
  height?: number;
  // Map-screen filter props (optional)
  visibleKinds?: Set<NodeKind>;
  visibleEtypes?: Set<EdgeType>;
  showAttackPath?: boolean;
  showResidual?: boolean;
  /** Node IDs to visually emphasise (e.g. shortest path highlight) */
  highlightNodeIds?: Set<string>;
}

interface Point {
  x: number;
  y: number;
}

interface ScissorsHitTarget {
  source: string;
  target: string;
  x: number;
  y: number;
  radius: number;
}

// Edge-type label map for full (non-compact) mode
const ETYPE_LABELS: Record<string, string> = {
  CAN_ESCALATE: 'escalate',
  DIRECT_ADMIN: 'admin',
  CAN_ACCESS:   'access',
  RULE_TO_SG:   '→ SG',
  USES_KEY:     'uses key',
  CAN_ASSUME:   'assume',
};

const DEFAULT_TONE = { ink: '#34746f', fill: '#e5f2ee' };
const CROWN_TONE = { ink: '#9a6e24', fill: '#f6ecd1' };
const ENTRY_TONE = { ink: '#a03c55', fill: '#f8e7ed' };
const NODE_TONES: Record<string, typeof DEFAULT_TONE> = {
  key: DEFAULT_TONE,
  user: DEFAULT_TONE,
  role: { ink: '#4c6599', fill: '#edf0fa' },
  sg: { ink: '#a4642d', fill: '#fbefe2' },
  stmt: { ink: '#865581', fill: '#f3eaf5' },
  bucket: CROWN_TONE,
};

export const AttackGraphCanvas: React.FC<AttackGraphCanvasProps> = ({
  nodes,
  edges: rawEdges,
  interdiction,
  selectedId = null,
  onSelect,
  compact = true,
  className = '',
  height,
  visibleKinds,
  visibleEtypes,
  showAttackPath = true,
  showResidual = true,
  highlightNodeIds,
}) => {
  // Follow the interdiction budget K: the cut set comes from interdiction.budget_table[K]
  // when the payload carries the table, else from interdiction.edges_interdicted. Without
  // interdiction data the edges' own isInterdicted flags are used unchanged.
  const edges = useMemo<iamEdges[]>(() => {
    if (!interdiction) return rawEdges;
    const table = (interdiction as iamRem & { budget_table?: Record<string, any> }).budget_table;
    const entry = table ? table[String(interdiction.budget)] : undefined;
    const cuts: Array<{ source: string; target: string }> | undefined = Array.isArray(entry?.edges_interdicted)
      ? entry.edges_interdicted
      : Array.isArray(interdiction.edges_interdicted)
      ? interdiction.edges_interdicted
      : undefined;
    if (!cuts) return rawEdges;
    const cutSet = new Set(cuts.map((c) => `${c.source}->${c.target}`));
    return rawEdges.map((e) => {
      const isCut = cutSet.has(`${e.source}->${e.target}`);
      return isCut === Boolean(e.isInterdicted) ? e : { ...e, isInterdicted: isCut };
    });
  }, [rawEdges, interdiction]);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);

  // Transform state: pan and zoom
  const [zoom, setZoom] = useState<number>(1.0);
  const [pan, setPan] = useState<Point>({ x: 0, y: 0 });
  const drag = useRef<{ origin: Point; pan: Point; moved: boolean } | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [focusedNodeId, setFocusedNodeId] = useState<string | null>(null);

  // Animation state: default to 1.0 for instant rendering
  const [animProgress, setAnimProgress] = useState<number>(1.0);
  const animRef = useRef<number | null>(null);
  const hasAnimatedRef = useRef<boolean>(false);

  // Hit target cache for click detection
  const hitTargetsRef = useRef<Array<{ id: string; x: number; y: number; r: number }>>([]);
  const scissorsTargetsRef = useRef<ScissorsHitTarget[]>([]);

  // Check prefers-reduced-motion, headless, and orchestrate entrance
  useEffect(() => {
    const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const isHeadless = typeof navigator !== 'undefined' && /HeadlessChrome|Lighthouse/i.test(navigator.userAgent);

    if (prefersReducedMotion || isHeadless || hasAnimatedRef.current) {
      setAnimProgress(1.0);
      hasAnimatedRef.current = true;
      return;
    }

    setAnimProgress(0);
    const startTime = performance.now();
    const duration = 800;

    const step = (now: number) => {
      const elapsed = now - startTime;
      const progress = Math.min(1.0, elapsed / duration);
      setAnimProgress(progress);
      if (progress < 1.0) {
        animRef.current = requestAnimationFrame(step);
      } else {
        hasAnimatedRef.current = true;
      }
    };

    animRef.current = requestAnimationFrame(step);

    return () => {
      if (animRef.current) {
        cancelAnimationFrame(animRef.current);
      }
    };
  }, []);

  // Coordinate transformation: virtual (0-1000, 0-500) -> canvas pixels
  // Uses uniform scaling to preserve aspect ratio + centering offset
  const getCanvasCoords = useCallback(
    (vx: number, vy: number, width: number, canvasH: number): Point => {
      const virtualW = 1000;
      const virtualH = 500;
      const scale = Math.min(Math.max(1, width - 56) / virtualW, Math.max(1, canvasH - 64) / virtualH);
      const horizontalScale = compact ? Math.min(Math.max(1, width - 56) / virtualW, scale * 1.65) : scale;
      const offsetX = (width - virtualW * horizontalScale) / 2;
      const offsetY = (canvasH - virtualH * scale) / 2;
      const px = (vx * horizontalScale + offsetX - width / 2) * zoom + width / 2 + pan.x;
      const py = (vy * scale + offsetY - canvasH / 2) * zoom + canvasH / 2 + pan.y;
      return { x: px, y: py };
    },
    [zoom, pan, compact]
  );

  // Helper to draw kind icons inside nodes
  const drawNodeKindIcon = (ctx: CanvasRenderingContext2D, x: number, y: number, kind: string, color: string) => {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.3;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    switch (kind) {
      case 'user': {
        ctx.beginPath();
        ctx.arc(x, y - 4, 3, 0, Math.PI * 2);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(x, y + 8, 6.5, Math.PI, 0);
        ctx.stroke();
        break;
      }
      case 'role': {
        ctx.beginPath();
        ctx.rect(x - 5, y - 6, 10, 12);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(x - 3, y - 2);
        ctx.lineTo(x + 3, y - 2);
        ctx.moveTo(x - 3, y + 2);
        ctx.lineTo(x + 3, y + 2);
        ctx.stroke();
        break;
      }
      case 'sg': {
        ctx.beginPath();
        ctx.moveTo(x, y - 6);
        ctx.lineTo(x + 5.5, y - 3.5);
        ctx.lineTo(x + 5.5, y + 1.5);
        ctx.quadraticCurveTo(x + 5.5, y + 7.5, x, y + 7.5);
        ctx.quadraticCurveTo(x - 5.5, y + 7.5, x - 5.5, y + 1.5);
        ctx.lineTo(x - 5.5, y - 3.5);
        ctx.closePath();
        ctx.stroke();
        break;
      }
      case 'bucket': {
        ctx.beginPath();
        ctx.ellipse(x, y - 4, 5.5, 2, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(x - 5.5, y - 4);
        ctx.lineTo(x - 4.5, y + 4.5);
        ctx.quadraticCurveTo(x, y + 6.5, x + 4.5, y + 4.5);
        ctx.lineTo(x + 5.5, y - 4);
        ctx.stroke();
        break;
      }
      case 'key': {
        ctx.beginPath();
        ctx.arc(x - 2.5, y, 3, 0, Math.PI * 2);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(x + 0.5, y);
        ctx.lineTo(x + 6, y);
        ctx.moveTo(x + 4, y);
        ctx.lineTo(x + 4, y + 2.5);
        ctx.stroke();
        break;
      }
      case 'stmt': {
        ctx.beginPath();
        ctx.rect(x - 4.5, y - 5.5, 9, 11);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(x - 2.5, y - 2);
        ctx.lineTo(x + 2.5, y - 2);
        ctx.moveTo(x - 2.5, y + 1.5);
        ctx.lineTo(x + 2.5, y + 1.5);
        ctx.stroke();
        break;
      }
      default: {
        ctx.beginPath();
        ctx.arc(x, y, 3, 0, Math.PI * 2);
        ctx.fill();
        break;
      }
    }
    ctx.restore();
  };

  // Helper to draw clean thin line-style scissors
  const drawThinLineScissors = (ctx: CanvasRenderingContext2D, x: number, y: number, edgeAngle: number) => {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(edgeAngle + Math.PI / 4);

    ctx.fillStyle = '#fff9f8';
    ctx.beginPath();
    ctx.arc(0, 0, 12, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = '#a9364d';
    ctx.lineWidth = 1.4;
    ctx.lineCap = 'round';

    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(8, -8);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(8, 8);
    ctx.stroke();

    ctx.fillStyle = '#BE3144';
    ctx.beginPath();
    ctx.arc(0, 0, 1.5, 0, Math.PI * 2);
    ctx.fill();

    ctx.beginPath();
    ctx.arc(-3.5, -3.5, 3, 0, Math.PI * 2);
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(-3.5, 3.5, 3, 0, Math.PI * 2);
    ctx.stroke();

    ctx.restore();
  };

  // Helper to draw clean directed arrowhead
  const drawArrowhead = (
    ctx: CanvasRenderingContext2D,
    x: number,
    y: number,
    angle: number,
    color: string
  ) => {
    const headLen = 7;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(
      x - headLen * Math.cos(angle - Math.PI / 6),
      y - headLen * Math.sin(angle - Math.PI / 6)
    );
    ctx.lineTo(
      x - headLen * Math.cos(angle + Math.PI / 6),
      y - headLen * Math.sin(angle + Math.PI / 6)
    );
    ctx.closePath();
    ctx.fill();
  };

  // Render routine
  const render = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    try {
      const width = canvas.clientWidth || 1000;
      const canvasHeight = canvas.clientHeight || height || 400;
      const dpr = window.devicePixelRatio || 1;

      // Handle high-DPI scaling
      if (canvas.width !== width * dpr || canvas.height !== canvasHeight * dpr) {
        canvas.width = width * dpr;
        canvas.height = canvasHeight * dpr;
      }

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, width, canvasHeight);

      // Node lookup map
      const nodeMap = new Map<string, iamNodes>();
      nodes.forEach((n) => nodeMap.set(n.id, n));

      // Clear hit targets
      hitTargetsRef.current = [];
      scissorsTargetsRef.current = [];

      // 3. Draw Edges (respecting filter props)
      edges.forEach((edge) => {
        // Filter by edge type visibility
        if (visibleEtypes && !visibleEtypes.has(edge.etype)) return;

        const isAttack = edge.isAttackPath;
        const isInterdicted = edge.isInterdicted;
        const isResidual = edge.residual;

        // Filter by path visibility toggles
        if (isAttack && !showAttackPath) return;
        if (isResidual && !showResidual) return;

        const src = nodeMap.get(edge.source);
        const tgt = nodeMap.get(edge.target);
        if (!src || !tgt) return;

        // Filter by node kind visibility
        if (visibleKinds && (!visibleKinds.has(src.kind) || !visibleKinds.has(tgt.kind))) return;

        const p1 = getCanvasCoords(src.x ?? 100, src.y ?? 100, width, canvasHeight);
        const p2 = getCanvasCoords(tgt.x ?? 100, tgt.y ?? 100, width, canvasHeight);

        const dx = p2.x - p1.x;
        const dy = p2.y - p1.y;
        const dist = Math.sqrt(dx * dx + dy * dy);
        if (dist === 0) return;

        // A gentle curve separates diagonal relationships without moving any node.
        const bend = Math.min(28, Math.abs(dy) * 0.22);
        const control = {
          x: (p1.x + p2.x) / 2 - (dy / dist) * bend,
          y: (p1.y + p2.y) / 2 + (dx / dist) * bend,
        };
        const angle = Math.atan2(p2.y - control.y, p2.x - control.x);
        const targetRadius = tgt.isCrownJewel ? 25 : 21;
        const arrow = {
          x: p2.x - Math.cos(angle) * targetRadius,
          y: p2.y - Math.sin(angle) * targetRadius,
        };
        const isHighlighted = !highlightNodeIds ||
          (highlightNodeIds.has(edge.source) && highlightNodeIds.has(edge.target));
        const dim = isHighlighted ? 1 : 0.16;
        const focus = selectedId === edge.source || selectedId === edge.target;
        const color = isAttack || isInterdicted ? '#ba455b' : isResidual ? '#268575' : '#799798';
        const progress = isAttack || isInterdicted ? animProgress : 1;
        const interpolate = (a: Point, b: Point, t: number) => ({
          x: a.x + (b.x - a.x) * t,
          y: a.y + (b.y - a.y) * t,
        });
        const startControl = interpolate(p1, control, progress);
        const end = interpolate(startControl, interpolate(control, arrow, progress), progress);
        const mid = interpolate(interpolate(p1, control, 0.5), interpolate(control, arrow, 0.5), 0.5);

        ctx.save();
        ctx.globalAlpha = dim * (isAttack || isInterdicted || focus ? 1 : 0.72);
        ctx.strokeStyle = color;
        ctx.lineWidth = isAttack || focus ? 2 : 1.35;
        ctx.setLineDash(isInterdicted ? [6, 5] : isResidual ? [3, 4] : []);
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.quadraticCurveTo(startControl.x, startControl.y, end.x, end.y);
        ctx.stroke();

        if (isInterdicted && progress > 0.5) {
          drawThinLineScissors(ctx, mid.x, mid.y, angle);
          scissorsTargetsRef.current.push({ source: edge.source, target: edge.target, x: mid.x, y: mid.y, radius: 12 });
        } else if (!isInterdicted && progress >= 0.95 && dist > targetRadius * 2) {
          drawArrowhead(ctx, arrow.x, arrow.y, angle, color);
        }

        if (!compact && dist > 80 && (focus || (isAttack && !isInterdicted))) {
          const label = ETYPE_LABELS[edge.etype] ?? edge.etype;
          ctx.font = '600 11px "Hanken Grotesk", sans-serif';
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          const labelWidth = ctx.measureText(label).width;
          ctx.fillStyle = '#f9fcfb';
          ctx.fillRect(mid.x - labelWidth / 2 - 4, mid.y - 17, labelWidth + 8, 14);
          ctx.fillStyle = isAttack ? '#9c304b' : '#426568';
          ctx.fillText(label, mid.x, mid.y - 10);
        }

        ctx.restore();
      });

      const visibleNodes = visibleKinds ? nodes.filter((node) => visibleKinds.has(node.kind)) : nodes;
      const positions = visibleNodes.map(node => ({
        node, point: getCanvasCoords(node.x ?? 100, node.y ?? 100, width, canvasHeight),
      }));

      for (const { node, point: { x, y } } of positions) {
        const active = selectedId === node.id || focusedNodeId === node.id || hoveredNodeId === node.id;
        const highlighted = !highlightNodeIds || highlightNodeIds.has(node.id);
        const { ink, fill } = node.isCrownJewel ? CROWN_TONE : node.isEntry ? ENTRY_TONE : NODE_TONES[node.kind] ?? DEFAULT_TONE;
        const radius = node.isCrownJewel ? 19 : 17;

        hitTargetsRef.current.push({ id: node.id, x, y, r: radius + 6 });
        ctx.save();
        ctx.globalAlpha = highlighted || active ? 1 : 0.30;
        ctx.fillStyle = fill;
        ctx.beginPath();
        ctx.arc(x, y, radius + 5, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = '#ffffff';
        ctx.strokeStyle = active ? '#0f6159' : ink;
        ctx.lineWidth = active ? 2.4 : 1.4;
        ctx.beginPath();
        if (node.isCrownJewel) {
          ctx.moveTo(x, y - radius);
          ctx.lineTo(x + radius, y);
          ctx.lineTo(x, y + radius);
          ctx.lineTo(x - radius, y);
          ctx.closePath();
        } else {
          ctx.arc(x, y, radius, 0, Math.PI * 2);
        }
        ctx.fill();
        ctx.stroke();
        drawNodeKindIcon(ctx, x, y, node.isCrownJewel ? 'bucket' : node.kind, ink);

        if ((width >= 420 && positions.length <= 60) || active || node.isCrownJewel) {
          ctx.font = '650 12px "Hanken Grotesk", sans-serif';
          ctx.textAlign = 'center';
          ctx.textBaseline = 'top';
          const near = positions.filter(({ node: other, point }) =>
            other.id !== node.id && Math.abs(y - point.y) < 25);
          const nearest = near.reduce((gap, { point }) => Math.min(gap, Math.abs(x - point.x)), 150);
          const maxLabel = Math.max(38, Math.min(compact ? 105 : 145, nearest - 9));
          let label = node.label;
          if (ctx.measureText(label).width > maxLabel) {
            while (label && ctx.measureText(label + '…').width > maxLabel) label = label.slice(0, -1);
            label += '…';
          }
          const half = ctx.measureText(label).width / 2;
          const labelX = Math.max(half + 4, Math.min(width - half - 4, x));
          ctx.fillStyle = '#16363d';
          ctx.fillText(label, labelX, y + radius + 9);
          if ((node.isCrownJewel || node.isEntry) && (!compact || width >= 520)) {
            ctx.font = '600 10px "Hanken Grotesk", sans-serif';
            ctx.fillStyle = ink;
            ctx.fillText(node.isCrownJewel ? 'Crown jewel' : 'Entry point', labelX, y + radius + 25);
          }
        }
        ctx.restore();
      }

      ctx.restore();
    } catch (err: any) {
      console.error('Canvas render error:', err);
      ctx.fillStyle = '#BE3144';
      ctx.font = '14px sans-serif';
      ctx.fillText('Render error: ' + (err?.message || String(err)), 20, 40);
    }
  }, [
    nodes,
    edges,
    animProgress,
    getCanvasCoords,
    selectedId,
    hoveredNodeId,
    focusedNodeId,
    height,
    compact,
    visibleKinds,
    visibleEtypes,
    showAttackPath,
    showResidual,
    highlightNodeIds,
  ]);

  // Redraw when properties, animation, or pan/zoom update
  useEffect(() => {
    render();
  }, [render]);

  // Handle Resize Crispness with ResizeObserver
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver(() => {
      render();
    });
    observer.observe(container);
    window.addEventListener('resize', render);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', render);
    };
  }, [render]);

  // Pointer capture keeps the gesture consistent across the canvas boundary.
  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!e.isPrimary || e.button !== 0) return;
    drag.current = { origin: { x: e.clientX, y: e.clientY }, pan, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!e.isPrimary) return;
    const gesture = drag.current;
    if (gesture) {
      const dx = e.clientX - gesture.origin.x;
      const dy = e.clientY - gesture.origin.y;
      gesture.moved ||= Math.hypot(dx, dy) >= 5;
      if (gesture.moved) setPan({ x: gesture.pan.x + dx, y: gesture.pan.y + dy });
      return;
    }
    const rect = e.currentTarget.getBoundingClientRect();
    const hit = hitTargetsRef.current.find(target =>
      Math.hypot(e.clientX - rect.left - target.x, e.clientY - rect.top - target.y) <= target.r);
    setHoveredNodeId(hit?.id ?? null);
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!e.isPrimary) return;
    const gesture = drag.current;
    drag.current = null;
    if (!gesture || gesture.moved) return;
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;
    const clickX = e.clientX - rect.left;
    const clickY = e.clientY - rect.top;

    for (const sTarget of scissorsTargetsRef.current) {
      const dist = Math.hypot(clickX - sTarget.x, clickY - sTarget.y);
      if (dist <= sTarget.radius) {
        if (onSelect) onSelect(sTarget.source);
        return;
      }
    }

    for (const target of hitTargetsRef.current) {
      const dist = Math.hypot(clickX - target.x, clickY - target.y);
      if (dist <= target.r) {
        if (onSelect) onSelect(target.id === selectedId ? null : target.id);
        return;
      }
    }
  };

  // Zoom controls
  const handleZoomIn = () => setZoom((z) => Math.min(2.0, z + 0.15));
  const handleZoomOut = () => setZoom((z) => Math.max(0.65, z - 0.15));
  const handleReset = () => {
    setZoom(1.0);
    setPan({ x: 0, y: 0 });
  };

  return (
    <div
      ref={containerRef}
      className={`graph-canvas relative w-full overflow-hidden select-none ${className}`}
      style={height ? { height: `${height}px` } : { height: '100%' }}
    >
      {/* 2D Canvas */}
      <canvas
        ref={canvasRef}
        width={1120}
        height={height || 600}
        className="w-full h-full block cursor-grab active:cursor-grabbing touch-none"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onLostPointerCapture={() => { drag.current = null; }}
        onPointerLeave={() => setHoveredNodeId(null)}
      />

      {/* Accessible visually hidden layer of focusable buttons mirroring canvas */}
      <div className="sr-only" aria-label="Interactive Cloud Attack Graph Nodes">
        {nodes.filter(node => !visibleKinds || visibleKinds.has(node.kind)).map((node) => (
          <button
            key={node.id}
            type="button"
            aria-label={`${node.kind}, risk score ${node.risk}, label: ${node.label}${
              node.isCrownJewel ? ', Crown jewel target' : ''
            }${node.isEntry ? ', Attacker entry point' : ''}`}
            onFocus={() => {
              setFocusedNodeId(node.id);
              if (onSelect) onSelect(node.id);
            }}
            onBlur={() => setFocusedNodeId(null)}
            onClick={() => onSelect && onSelect(node.id)}
          >
            {node.label}
          </button>
        ))}
      </div>

      <div className="graph-zoom" role="group" aria-label="Graph zoom controls">
        <button type="button" onClick={handleZoomIn} aria-label="Zoom in" title="Zoom in"><Plus size={16}/></button>
        <button type="button" onClick={handleZoomOut} aria-label="Zoom out" title="Zoom out"><Minus size={16}/></button>
        <button type="button" onClick={handleReset} aria-label="Reset zoom and center" title="Reset view"><Maximize size={15}/></button>
      </div>
      {nodes.length > 0 && (
        <div className="graph-legend" aria-label="Graph legend">
          <span><i className="graph-legend-line attack"/>Attack path</span>
          <span><i className="graph-legend-line residual"/>Residual path</span>
          <span><Scissors size={13}/>Interdicted</span>
          <span><i className="graph-legend-crown"/>Crown jewel</span>
        </div>
      )}
    </div>
  );
};
