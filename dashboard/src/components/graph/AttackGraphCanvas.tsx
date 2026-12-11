import React, { useRef, useEffect, useState, useCallback, useMemo } from 'react';
import { iamNodes, iamEdges, iamRem, NodeKind, EdgeType } from '../../types';
import { Plus, Minus, Maximize, Scissors, Layers } from 'lucide-react';

interface AttackGraphCanvasProps {
  nodes: iamNodes[];
  edges: iamEdges[];
  interdiction?: iamRem;
  selectedId?: string | null;
  onSelect?: (id: string | null) => void;
  compact?: boolean;
  className?: string;
  height?: number;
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

interface LayoutNode {
  node: iamNodes;
  wx: number;
  wy: number;
  rank: number;
  collapsedCount?: number;
  collapsedIds?: string[];
}

const ETYPE_LABELS: Record<string, string> = {
  CAN_ESCALATE: 'CAN ESCALATE',
  DIRECT_ADMIN: 'DIRECT ADMIN',
  CAN_ACCESS: 'CAN ACCESS',
  RULE_TO_SG: 'INGRESS RULE',
  USES_KEY: 'USES KEY',
  CAN_ASSUME: 'CAN ASSUME',
  HAS_POLICY: 'HAS POLICY',
  EXPOSES: 'EXPOSES',
};

const DEFAULT_TONE = { ink: '#1D6B63', fill: '#E5F3EE', pillBg: '#EAF6F2' };
const CROWN_TONE = { ink: '#9A6314', fill: '#F8ECD0', pillBg: '#FBF2DC' };
const ENTRY_TONE = { ink: '#A0324B', fill: '#FBE7EC', pillBg: '#FDECF0' };
const NODE_TONES: Record<string, typeof DEFAULT_TONE> = {
  key: DEFAULT_TONE,
  user: DEFAULT_TONE,
  role: { ink: '#2F5B84', fill: '#E7EFF8', pillBg: '#EDF4FB' },
  sg: { ink: '#9C5B21', fill: '#FBEEDF', pillBg: '#FDF3E7' },
  stmt: { ink: '#6E4C85', fill: '#F1EAF6', pillBg: '#F6EFFB' },
  bucket: CROWN_TONE,
};

/**
 * Compute a deterministic left-to-right Sugiyama-style layered DAG layout so
 * nodes never pile vertically on top of each other regardless of backend coords.
 */
function computeLayeredLayout(
  visibleNodes: iamNodes[],
  visibleEdges: iamEdges[],
  compact: boolean,
  groupUnlinkedLeaves: boolean
): {
  layoutNodes: LayoutNode[];
  visibleEdges: iamEdges[];
  bounds: { minX: number; minY: number; maxX: number; maxY: number; width: number; height: number };
  collapsedGroups: Map<string, string[]>;
} {
  if (visibleNodes.length === 0) {
    return {
      layoutNodes: [],
      visibleEdges: [],
      bounds: { minX: 0, minY: 0, maxX: 900, maxY: 440, width: 900, height: 440 },
      collapsedGroups: new Map(),
    };
  }

  const byId = new Map<string, iamNodes>();
  visibleNodes.forEach((n) => byId.set(n.id, n));

  const outAdj = new Map<string, string[]>();
  const inAdj = new Map<string, string[]>();
  visibleNodes.forEach((n) => {
    outAdj.set(n.id, []);
    inAdj.set(n.id, []);
  });
  visibleEdges.forEach((e) => {
    if (byId.has(e.source) && byId.has(e.target)) {
      outAdj.get(e.source)!.push(e.target);
      inAdj.get(e.target)!.push(e.source);
    }
  });

  // Optionally collapse unlinked non-attack leaf crown jewels/buckets into a clean expandable group node
  let activeNodes = visibleNodes;
  const collapsedGroups = new Map<string, string[]>();
  if (groupUnlinkedLeaves) {
    const isolatedLeaves = visibleNodes.filter(
      (n) =>
        (n.kind === 'bucket' || n.isCrownJewel) &&
        (inAdj.get(n.id)?.length || 0) === 0 &&
        (outAdj.get(n.id)?.length || 0) === 0
    );
    if (isolatedLeaves.length >= 3) {
      const rep = isolatedLeaves[0];
      const groupedIds = isolatedLeaves.map((n) => n.id);
      collapsedGroups.set(rep.id, groupedIds);
      const dropSet = new Set(groupedIds.slice(1));
      activeNodes = visibleNodes.filter((n) => !dropSet.has(n.id));
    }
  }

  const activeSet = new Set(activeNodes.map((n) => n.id));
  const filteredEdges = visibleEdges.filter((e) => activeSet.has(e.source) && activeSet.has(e.target));

  // Topological longest-path rank assignment (with cycle protection)
  const rank = new Map<string, number>();
  const kindBaseRank: Record<string, number> = {
    key: 0,
    user: 0,
    role: 1,
    sg: 1,
    stmt: 2,
    bucket: 3,
  };

  activeNodes.forEach((n) => {
    const inDeg = inAdj.get(n.id)?.length || 0;
    const outDeg = outAdj.get(n.id)?.length || 0;
    if (n.id === 'INTERNET' || (n.isEntry && inDeg === 0)) {
      rank.set(n.id, 0);
    } else if (inDeg === 0 && outDeg === 0) {
      rank.set(n.id, n.isCrownJewel || n.kind === 'bucket' ? 3 : kindBaseRank[n.kind] ?? 0);
    } else {
      rank.set(n.id, n.isEntry ? 0 : 1);
    }
  });

  // Relax ranks along directed edges up to |V| iterations (cycle-safe)
  const maxIter = Math.min(activeNodes.length + 2, 16);
  for (let iter = 0; iter < maxIter; iter++) {
    let changed = false;
    for (const e of filteredEdges) {
      const rSrc = rank.get(e.source) ?? 0;
      const rTgt = rank.get(e.target) ?? 0;
      if (rSrc + 1 > rTgt && rSrc + 1 <= maxIter) {
        rank.set(e.target, rSrc + 1);
        changed = true;
      }
    }
    if (!changed) break;
  }

  // Push crown jewels / buckets onto the rightmost column so targets align cleanly
  let maxConnectedRank = 0;
  rank.forEach((r, id) => {
    const n = byId.get(id);
    if (n && !n.isCrownJewel && n.kind !== 'bucket' && r > maxConnectedRank) {
      maxConnectedRank = r;
    }
  });
  const targetRank = Math.max(1, maxConnectedRank + 1);
  activeNodes.forEach((n) => {
    if (n.isCrownJewel || n.kind === 'bucket') {
      rank.set(n.id, Math.max(rank.get(n.id) ?? targetRank, targetRank));
    }
  });

  // Separate connected graph components vs isolated unlinked nodes cleanly
  const hasAnyEdge = (id: string) =>
    filteredEdges.some((e) => e.source === id || e.target === id);

  // Group nodes by rank
  const columns = new Map<number, iamNodes[]>();
  activeNodes.forEach((n) => {
    const r = rank.get(n.id) ?? 0;
    if (!columns.has(r)) columns.set(r, []);
    columns.get(r)!.push(n);
  });

  // Order within each column: connected attack-path nodes first, then barycenter, then isolated nodes
  const sortedRanks = Array.from(columns.keys()).sort((a, b) => a - b);
  const preliminaryY = new Map<string, number>();

  // Pass 1: initial order inside columns
  sortedRanks.forEach((r) => {
    const col = columns.get(r)!;
    col.sort((a, b) => {
      const aConn = hasAnyEdge(a.id) ? 0 : 1;
      const bConn = hasAnyEdge(b.id) ? 0 : 1;
      if (aConn !== bConn) return aConn - bConn;
      const ay = a.y ?? 250;
      const by = b.y ?? 250;
      if (Math.abs(ay - by) > 4) return ay - by;
      return a.label.localeCompare(b.label);
    });
    col.forEach((n, idx) => preliminaryY.set(n.id, idx));
  });

  // Pass 2: barycenter ordering from incoming neighbors to minimize edge crossings
  sortedRanks.forEach((r) => {
    if (r === sortedRanks[0]) return;
    const col = columns.get(r)!;
    col.sort((a, b) => {
      const aConn = hasAnyEdge(a.id) ? 0 : 1;
      const bConn = hasAnyEdge(b.id) ? 0 : 1;
      if (aConn !== bConn) return aConn - bConn;
      const predsA = inAdj.get(a.id) || [];
      const predsB = inAdj.get(b.id) || [];
      const avgA = predsA.length ? predsA.reduce((s, p) => s + (preliminaryY.get(p) ?? 0), 0) / predsA.length : 999;
      const avgB = predsB.length ? predsB.reduce((s, p) => s + (preliminaryY.get(p) ?? 0), 0) / predsB.length : 999;
      if (Math.abs(avgA - avgB) > 0.01) return avgA - avgB;
      return a.label.localeCompare(b.label);
    });
    col.forEach((n, idx) => preliminaryY.set(n.id, idx));
  });

  const colGap = compact ? 210 : 265;
  const rowGap = compact ? 98 : 122;

  const maxColLen = sortedRanks.reduce((m, r) => Math.max(m, columns.get(r)!.length), 1);
  const totalHeight = Math.max(380, maxColLen * rowGap);

  const layoutNodes: LayoutNode[] = [];
  sortedRanks.forEach((r, colIdx) => {
    const col = columns.get(r)!;
    const colHeight = (col.length - 1) * rowGap;
    const startY = (totalHeight - colHeight) / 2;
    col.forEach((n, idx) => {
      const grouped = collapsedGroups.get(n.id);
      layoutNodes.push({
        node: n,
        wx: 120 + colIdx * colGap,
        wy: startY + idx * rowGap,
        rank: r,
        collapsedCount: grouped ? grouped.length : undefined,
        collapsedIds: grouped,
      });
    });
  });

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  layoutNodes.forEach((ln) => {
    minX = Math.min(minX, ln.wx - 90);
    maxX = Math.max(maxX, ln.wx + 90);
    minY = Math.min(minY, ln.wy - 55);
    maxY = Math.max(maxY, ln.wy + 78);
  });

  return {
    layoutNodes,
    visibleEdges: filteredEdges,
    bounds: {
      minX,
      minY,
      maxX,
      maxY,
      width: Math.max(300, maxX - minX),
      height: Math.max(240, maxY - minY),
    },
    collapsedGroups,
  };
}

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

  const [zoom, setZoom] = useState<number>(1.0);
  const [pan, setPan] = useState<Point>({ x: 0, y: 0 });
  const drag = useRef<{ origin: Point; pan: Point; moved: boolean } | null>(null);
  const [hoveredNode, setHoveredNode] = useState<{ node: iamNodes; x: number; y: number; groupedCount?: number } | null>(null);
  const [focusedNodeId, setFocusedNodeId] = useState<string | null>(null);
  const [groupUnlinked, setGroupUnlinked] = useState<boolean>(false);

  const [animProgress, setAnimProgress] = useState<number>(1.0);
  const animRef = useRef<number | null>(null);
  const hasAnimatedRef = useRef<boolean>(false);

  const hitTargetsRef = useRef<Array<{ id: string; node: iamNodes; x: number; y: number; r: number; groupedCount?: number }>>([]);
  const scissorsTargetsRef = useRef<ScissorsHitTarget[]>([]);

  // Filter nodes/edges first before laying them out cleanly
  const visibleNodesList = useMemo(
    () => (visibleKinds ? nodes.filter((n) => visibleKinds.has(n.kind)) : nodes),
    [nodes, visibleKinds]
  );

  const visibleEdgesList = useMemo(() => {
    const idSet = new Set(visibleNodesList.map((n) => n.id));
    return edges.filter((e) => {
      if (visibleEtypes && !visibleEtypes.has(e.etype)) return false;
      if (e.isAttackPath && !showAttackPath) return false;
      if (e.residual && !showResidual) return false;
      return idSet.has(e.source) && idSet.has(e.target);
    });
  }, [edges, visibleNodesList, visibleEtypes, showAttackPath, showResidual]);

  const hasGroupableSiblings = useMemo(() => {
    if (compact) return false;
    const connected = new Set<string>();
    edges.forEach((e) => {
      connected.add(e.source);
      connected.add(e.target);
    });
    const isolatedBuckets = visibleNodesList.filter(
      (n) => (n.kind === 'bucket' || n.isCrownJewel) && !connected.has(n.id)
    );
    return isolatedBuckets.length >= 3;
  }, [compact, edges, visibleNodesList]);

  const layout = useMemo(
    () => computeLayeredLayout(visibleNodesList, visibleEdgesList, compact, groupUnlinked),
    [visibleNodesList, visibleEdgesList, compact, groupUnlinked]
  );

  // Reset pan/zoom to neatly fit when graph topology or grouping changes
  useEffect(() => {
    setZoom(1.0);
    setPan({ x: 0, y: 0 });
  }, [nodes.length, edges.length, groupUnlinked]);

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
    const duration = 650;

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
      if (animRef.current) cancelAnimationFrame(animRef.current);
    };
  }, []);

  const worldToCanvas = useCallback(
    (wx: number, wy: number, width: number, canvasH: number): Point => {
      const { bounds } = layout;
      const padX = compact ? 36 : 54;
      const padY = compact ? 32 : 46;
      const fitScale = Math.min(
        Math.max(0.35, (width - padX) / bounds.width),
        Math.max(0.35, (canvasH - padY) / bounds.height)
      );
      const baseScale = Math.min(compact ? 1.15 : 1.08, fitScale);
      const worldCenterX = bounds.minX + bounds.width / 2;
      const worldCenterY = bounds.minY + bounds.height / 2;
      return {
        x: (wx - worldCenterX) * baseScale * zoom + width / 2 + pan.x,
        y: (wy - worldCenterY) * baseScale * zoom + canvasH / 2 + pan.y,
      };
    },
    [layout, zoom, pan, compact]
  );

  const drawNodeKindIcon = (ctx: CanvasRenderingContext2D, x: number, y: number, kind: string, color: string) => {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.4;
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
        ctx.moveTo(x, y - 6.5);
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
        ctx.arc(x, y, 3.2, 0, Math.PI * 2);
        ctx.fill();
        break;
      }
    }
    ctx.restore();
  };

  const drawThinLineScissors = (ctx: CanvasRenderingContext2D, x: number, y: number, edgeAngle: number) => {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(edgeAngle + Math.PI / 4);

    ctx.fillStyle = '#fff9f8';
    ctx.strokeStyle = '#d89ca7';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(0, 0, 12.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();

    ctx.strokeStyle = '#a9364d';
    ctx.lineWidth = 1.45;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(7.5, -7.5);
    ctx.moveTo(0, 0);
    ctx.lineTo(7.5, 7.5);
    ctx.stroke();

    ctx.fillStyle = '#BE3144';
    ctx.beginPath();
    ctx.arc(0, 0, 1.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.beginPath();
    ctx.arc(-3.5, -3.5, 2.8, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(-3.5, 3.5, 2.8, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  };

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
    ctx.lineTo(x - headLen * Math.cos(angle - Math.PI / 6), y - headLen * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(x - headLen * Math.cos(angle + Math.PI / 6), y - headLen * Math.sin(angle + Math.PI / 6));
    ctx.closePath();
    ctx.fill();
  };

  const drawRoundedPill = (
    ctx: CanvasRenderingContext2D,
    cx: number,
    cy: number,
    text: string,
    fg: string,
    bg: string,
    border: string,
    font = '600 10px "Hanken Grotesk", sans-serif'
  ) => {
    ctx.save();
    ctx.font = font;
    const tw = ctx.measureText(text).width;
    const pw = tw + 12;
    const ph = 16;
    const x = cx - pw / 2;
    const y = cy - ph / 2;
    const r = 8;
    ctx.fillStyle = bg;
    ctx.strokeStyle = border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + pw - r, y);
    ctx.quadraticCurveTo(x + pw, y, x + pw, y + r);
    ctx.lineTo(x + pw, y + ph - r);
    ctx.quadraticCurveTo(x + pw, y + ph, x + pw - r, y + ph);
    ctx.lineTo(x + r, y + ph);
    ctx.quadraticCurveTo(x, y + ph, x, y + ph - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = fg;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, cx, cy + 0.5);
    ctx.restore();
  };

  const render = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    try {
      const width = canvas.clientWidth || 1000;
      const canvasHeight = canvas.clientHeight || height || 400;
      const dpr = window.devicePixelRatio || 1;

      if (canvas.width !== width * dpr || canvas.height !== canvasHeight * dpr) {
        canvas.width = width * dpr;
        canvas.height = canvasHeight * dpr;
      }

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, width, canvasHeight);

      hitTargetsRef.current = [];
      scissorsTargetsRef.current = [];

      const posMap = new Map<string, { ln: LayoutNode; p: Point }>();
      layout.layoutNodes.forEach((ln) => {
        posMap.set(ln.node.id, { ln, p: worldToCanvas(ln.wx, ln.wy, width, canvasHeight) });
      });

      const placedEdgeLabels: Array<{ x: number; y: number }> = [];

      // 1. Draw smooth cubic S-curve edges
      layout.visibleEdges.forEach((edge, idx) => {
        const srcEntry = posMap.get(edge.source);
        const tgtEntry = posMap.get(edge.target);
        if (!srcEntry || !tgtEntry) return;

        const p1 = srcEntry.p;
        const p2 = tgtEntry.p;
        const dx = p2.x - p1.x;
        const dy = p2.y - p1.y;
        const dist = Math.hypot(dx, dy);
        if (dist < 1) return;

        const targetRadius = tgtEntry.ln.node.isCrownJewel ? 25 : 22;
        const curveSpan = Math.max(48, Math.abs(dx) * 0.48);
        const c1 = { x: p1.x + (dx >= 0 ? curveSpan : -curveSpan), y: p1.y };
        const c2 = { x: p2.x - (dx >= 0 ? curveSpan : -curveSpan), y: p2.y };

        const endTangentAngle = Math.atan2(p2.y - c2.y, p2.x - c2.x);
        const arrowEnd = {
          x: p2.x - Math.cos(endTangentAngle) * targetRadius,
          y: p2.y - Math.sin(endTangentAngle) * targetRadius,
        };

        const cubicAt = (t: number): Point => {
          const mt = 1 - t;
          return {
            x: mt * mt * mt * p1.x + 3 * mt * mt * t * c1.x + 3 * mt * t * t * c2.x + t * t * t * arrowEnd.x,
            y: mt * mt * mt * p1.y + 3 * mt * mt * t * c1.y + 3 * mt * t * t * c2.y + t * t * t * arrowEnd.y,
          };
        };

        const isAttack = edge.isAttackPath;
        const isInterdicted = edge.isInterdicted;
        const isResidual = edge.residual;
        const isHighlighted = !highlightNodeIds || (highlightNodeIds.has(edge.source) && highlightNodeIds.has(edge.target));
        const focus = selectedId === edge.source || selectedId === edge.target || hoveredNode?.node.id === edge.source || hoveredNode?.node.id === edge.target;
        const dim = isHighlighted || focus ? 1 : 0.16;

        const color = isAttack || isInterdicted ? '#ba455b' : isResidual ? '#268575' : '#859fa0';
        const prog = isAttack || isInterdicted ? animProgress : 1;

        ctx.save();
        ctx.globalAlpha = dim * (isAttack || isInterdicted || focus ? 1 : 0.78);
        ctx.strokeStyle = color;
        ctx.lineWidth = isAttack || focus ? 2.1 : 1.4;
        ctx.setLineDash(isInterdicted ? [6, 5] : isResidual ? [3, 4] : []);

        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        if (prog >= 0.99) {
          ctx.bezierCurveTo(c1.x, c1.y, c2.x, c2.y, arrowEnd.x, arrowEnd.y);
        } else {
          const steps = 16;
          for (let s = 1; s <= steps; s++) {
            const pt = cubicAt((s / steps) * prog);
            ctx.lineTo(pt.x, pt.y);
          }
        }
        ctx.stroke();

        const mid = cubicAt(0.5);
        if (isInterdicted && prog > 0.5) {
          drawThinLineScissors(ctx, mid.x, mid.y, endTangentAngle);
          scissorsTargetsRef.current.push({ source: edge.source, target: edge.target, x: mid.x, y: mid.y, radius: 13 });
        } else if (!isInterdicted && prog >= 0.95 && dist > targetRadius * 2) {
          drawArrowhead(ctx, arrowEnd.x, arrowEnd.y, endTangentAngle, color);
        }

        // Edge relationship pill label with anti-collision check
        if (!compact && dist > 95 && (focus || isAttack || visibleEdgesList.length <= 14)) {
          const tSample = idx % 2 === 0 ? 0.46 : 0.56;
          const lp = cubicAt(tSample);
          const collides = placedEdgeLabels.some((prev) => Math.abs(prev.x - lp.x) < 68 && Math.abs(prev.y - lp.y) < 18);
          if (!collides || focus) {
            placedEdgeLabels.push(lp);
            const rawLabel = ETYPE_LABELS[edge.etype] ?? edge.etype;
            drawRoundedPill(
              ctx,
              lp.x,
              lp.y,
              rawLabel,
              isAttack ? '#9c304b' : '#355c61',
              '#fafdfb',
              isAttack ? '#e7bac4' : '#d1e1de',
              '600 9.5px "Hanken Grotesk", sans-serif'
            );
          }
        }
        ctx.restore();
      });

      // 2. Draw crisp Wiz-inspired node cards with ARGUS palette & halos
      for (const ln of layout.layoutNodes) {
        const entry = posMap.get(ln.node.id);
        if (!entry) continue;
        const { node } = ln;
        const { x, y } = entry.p;
        const active = selectedId === node.id || focusedNodeId === node.id || hoveredNode?.node.id === node.id;
        const highlighted = !highlightNodeIds || highlightNodeIds.has(node.id);
        const tone = node.isCrownJewel ? CROWN_TONE : node.isEntry ? ENTRY_TONE : NODE_TONES[node.kind] ?? DEFAULT_TONE;
        const radius = node.isCrownJewel ? 20 : node.isEntry ? 19 : 18;

        hitTargetsRef.current.push({ id: node.id, node, x, y, r: radius + 7, groupedCount: ln.collapsedCount });

        ctx.save();
        ctx.globalAlpha = highlighted || active ? 1 : 0.28;

        // Soft outer halo ring
        ctx.fillStyle = tone.fill;
        ctx.beginPath();
        if (node.isCrownJewel) {
          const hr = radius + 6;
          ctx.moveTo(x, y - hr);
          ctx.lineTo(x + hr, y);
          ctx.lineTo(x, y + hr);
          ctx.lineTo(x - hr, y);
          ctx.closePath();
        } else {
          ctx.arc(x, y, radius + 6, 0, Math.PI * 2);
        }
        ctx.fill();

        // Crisp white card circle/diamond
        ctx.shadowColor = active ? 'rgba(10, 46, 51, 0.16)' : 'rgba(10, 46, 51, 0.06)';
        ctx.shadowBlur = active ? 10 : 5;
        ctx.shadowOffsetY = 2;
        ctx.fillStyle = '#ffffff';
        ctx.strokeStyle = active ? '#0f6159' : tone.ink;
        ctx.lineWidth = active ? 2.5 : 1.6;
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
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
        ctx.stroke();

        drawNodeKindIcon(ctx, x, y, node.isCrownJewel ? 'bucket' : node.kind, tone.ink);

        // Top-right badge: either "+N" grouped count or alert risk marker
        if (ln.collapsedCount && ln.collapsedCount > 1) {
          drawRoundedPill(
            ctx,
            x + radius + 2,
            y - radius + 2,
            `+${ln.collapsedCount - 1}`,
            '#ffffff',
            '#2F5B84',
            '#ffffff',
            '700 9.5px "Hanken Grotesk", sans-serif'
          );
        } else if (node.risk >= 0.7 || node.isEntry) {
          ctx.fillStyle = node.isEntry ? '#BA3B54' : '#C8781C';
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.arc(x + radius * 0.72, y - radius * 0.72, 4.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }

        // Crisp translucent label backing + two-line title + semantic role pill
        if (width >= 340 || active || node.isCrownJewel) {
          ctx.font = '650 11.5px "Hanken Grotesk", sans-serif';
          const maxLabelW = compact ? 132 : 176;
          let label = ln.collapsedCount
            ? `${ln.collapsedCount} unlinked stores`
            : node.label;
          if (ctx.measureText(label).width > maxLabelW) {
            while (label.length > 2 && ctx.measureText(label + '…').width > maxLabelW) {
              label = label.slice(0, -1);
            }
            label += '…';
          }
          const lw = ctx.measureText(label).width;
          const labelY = y + radius + 8;

          ctx.fillStyle = 'rgba(249, 252, 251, 0.92)';
          ctx.fillRect(x - lw / 2 - 5, labelY - 1, lw + 10, 15);
          ctx.fillStyle = '#123137';
          ctx.textAlign = 'center';
          ctx.textBaseline = 'top';
          ctx.fillText(label, x, labelY);

          if (!compact || width >= 540 || node.isCrownJewel || node.isEntry) {
            const subLabel = ln.collapsedCount
              ? 'Click Group button to expand'
              : node.isCrownJewel
              ? 'Crown jewel'
              : node.isEntry
              ? 'Entry point'
              : node.kind.toUpperCase();
            drawRoundedPill(
              ctx,
              x,
              labelY + 24,
              subLabel,
              tone.ink,
              tone.pillBg,
              'rgba(10, 46, 51, 0.12)',
              '600 9.5px "Hanken Grotesk", sans-serif'
            );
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
    layout,
    visibleEdgesList.length,
    animProgress,
    worldToCanvas,
    selectedId,
    hoveredNode,
    focusedNodeId,
    height,
    compact,
    highlightNodeIds,
  ]);

  useEffect(() => {
    render();
  }, [render]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver(() => render());
    observer.observe(container);
    window.addEventListener('resize', render);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', render);
    };
  }, [render]);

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
    const cx = e.clientX - rect.left;
    const cy = e.clientY - rect.top;
    const hit = hitTargetsRef.current.find((target) => Math.hypot(cx - target.x, cy - target.y) <= target.r);
    setHoveredNode(hit ? { node: hit.node, x: hit.x, y: hit.y, groupedCount: hit.groupedCount } : null);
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
      if (Math.hypot(clickX - sTarget.x, clickY - sTarget.y) <= sTarget.radius) {
        if (onSelect) onSelect(sTarget.source);
        return;
      }
    }

    for (const target of hitTargetsRef.current) {
      if (Math.hypot(clickX - target.x, clickY - target.y) <= target.r) {
        if (target.groupedCount && target.groupedCount > 1) {
          setGroupUnlinked(false);
        }
        if (onSelect) onSelect(target.id === selectedId ? null : target.id);
        return;
      }
    }
  };

  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    if (compact) return;
    if (e.ctrlKey || e.metaKey || Math.abs(e.deltaY) > 0) {
      const factor = e.deltaY < 0 ? 0.1 : -0.1;
      setZoom((z) => Math.min(2.4, Math.max(0.5, Number((z + factor).toFixed(2)))));
    }
  };

  const handleZoomIn = () => setZoom((z) => Math.min(2.4, Number((z + 0.15).toFixed(2))));
  const handleZoomOut = () => setZoom((z) => Math.max(0.5, Number((z - 0.15).toFixed(2))));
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
      <canvas
        ref={canvasRef}
        width={1120}
        height={height || 620}
        className="w-full h-full block cursor-grab active:cursor-grabbing touch-none"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onWheel={handleWheel}
        onLostPointerCapture={() => {
          drag.current = null;
        }}
        onPointerLeave={() => setHoveredNode(null)}
      />

      {hoveredNode && !compact && (
        <div
          className="pointer-events-none absolute z-10 px-2.5 py-1.5 rounded-md bg-paper/95 border border-ink-border shadow-soft text-[11px] text-ink max-w-[260px]"
          style={{
            left: Math.max(12, hoveredNode.x - 10),
            top: Math.max(12, hoveredNode.y - 54),
          }}
        >
          <p className="font-semibold truncate">{hoveredNode.node.label}</p>
          <p className="font-mono text-ink-muted text-[10px]">
            {hoveredNode.node.kind} · risk {Math.round((hoveredNode.node.risk || 0) * 100)}%
            {hoveredNode.groupedCount ? ` · group of ${hoveredNode.groupedCount}` : ''}
          </p>
        </div>
      )}

      <div className="sr-only" aria-label="Interactive Cloud Attack Graph Nodes">
        {visibleNodesList.map((node) => (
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
        {hasGroupableSiblings && (
          <button
            type="button"
            onClick={() => setGroupUnlinked((v) => !v)}
            aria-pressed={groupUnlinked}
            title={groupUnlinked ? 'Expand unlinked targets' : 'Group unlinked buckets cleanly'}
            aria-label="Toggle group unlinked targets"
          >
            <Layers size={15} />
          </button>
        )}
        <button type="button" onClick={handleZoomIn} aria-label="Zoom in" title="Zoom in">
          <Plus size={16} />
        </button>
        <button type="button" onClick={handleZoomOut} aria-label="Zoom out" title="Zoom out">
          <Minus size={16} />
        </button>
        <button type="button" onClick={handleReset} aria-label="Reset zoom and center" title="Fit graph to view">
          <Maximize size={15} />
        </button>
      </div>

      {nodes.length > 0 && (
        <div className="graph-legend" aria-label="Graph legend">
          <span>
            <i className="graph-legend-line attack" />
            Attack path
          </span>
          <span>
            <i className="graph-legend-line residual" />
            Residual path
          </span>
          <span>
            <Scissors size={13} />
            Interdicted
          </span>
          <span>
            <i className="graph-legend-crown" />
            Crown jewel
          </span>
        </div>
      )}
    </div>
  );
};
