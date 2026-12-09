import {useEffect, useState, useRef, useCallback, useMemo} from 'react';
import {Link, useLocation, useParams} from 'react-router-dom';
import {
  Activity, AlertTriangle, Building2, CheckCircle2, ChevronRight,
  Eye, Home, Loader2, Maximize2, Minimize2, MousePointer, Network,
  RefreshCw, Search, Server, Wifi, X, Zap, ZoomIn, ZoomOut, HelpCircle,
  Info, LayoutDashboard, Ruler, Settings
} from 'lucide-react';
import {api} from './api';
import {can} from './api';
import {User} from './api';
import './equipment.css';

type NodeType = 'switch' | 'ap' | 'controller' | 'external';
type LinkProtocol = 'LLDP' | 'CDP';

interface TopologyNode {
  id: string;
  hostname: string;
  ip: string;
  tipo: 'switch' | 'ap' | 'controller' | 'external';
  marca: string;
  facultad_zona: string;
  estado: 'up' | 'down' | 'unknown';
  unmanaged: boolean;
  x?: number;
  y?: number;
}

interface TopologyLink {
  source: string;
  target: string;
  local_port: string;
  remote_port: string;
  protocol: 'LLDP' | 'CDP';
  estado: 'up' | 'down';
}

interface TopologyData {
  nodes: TopologyNode[];
  links: TopologyLink[];
  stats: {
    total_nodes: number;
    total_links: number;
    unmanaged_neighbors: number;
    by_type: Record<string, number>;
    by_faculty: Record<string, number>;
  };
}

interface TopologyStats {
  total_nodes: number;
  total_links: number;
  unmanaged_neighbors: number;
  by_type: Record<string, number>;
  by_faculty: Record<string, number>;
}

export default function Topology({user, canCreate, canEdit, canDelete, canSync}: {user: User; canCreate: boolean; canEdit: boolean; canDelete: boolean; canSync: boolean}) {
  const [data, setData] = useState<TopologyData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [faculties, setFaculties] = useState<string[]>([]);
  const [selectedFaculty, setSelectedFaculty] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedNode, setSelectedNode] = useState<TopologyNode | null>(null);
  const [selectedLink, setSelectedLink] = useState<{source: string; target: string; local_port: string; remote_port: string; protocol: string; estado: string} | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [viewMode, setViewMode] = useState<'hierarchical' | 'force' | 'circular'>('force');
  const [showUnmanaged, setShowUnmanaged] = useState(true);
  
  // Canvas/zoom state
  const svgRef = useRef<SVGSVGElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [transform, setTransform] = useState({x: 0, y: 0, scale: 1});
  const [isDragging, setIsDragging] = useState(false);
  const dragStart = useRef({x: 0, y: 0});
  const [dimensions, setDimensions] = useState({width: 800, height: 600});

  // Force-directed layout simulation
  const [positions, setPositions] = useState<Record<string, {x: number; y: number}>>({});
  const simulationRef = useRef<any>(null);

  async function loadFaculties() {
    try {
      const res = await api<{faculties: {id: string; name: string}[]}>('/faculties');
      setFaculties(res.faculties.map(f => f.name));
    } catch {
      setFaculties([]);
    }
  }

  async function loadTopology() {
    setLoading(true);
    setError('');
    try {
      const params = new URLSearchParams();
      if (selectedFaculty !== 'all') params.append('facultad_zona', selectedFaculty);
      const res = await api<{nodes: TopologyNode[]; links: any[]; stats: TopologyStats}>(`/topology?${params.toString()}`);
      setData({nodes: res.nodes, links: res.links, stats: res.stats});
      // Iniciar layout
      setTimeout(() => runForceLayout(res.nodes, res.links), 100);
    } catch (e) {
      setError('No se pudo cargar la topología: ' + (e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  async function refreshTopology() {
    setLoading(true);
    setError('');
    setNotice('');
    try {
      const res = await api<{status: string; message: string; stats: TopologyStats}>('/topology/refresh', 'POST', {});
      setNotice(res.message);
      // Recargar datos
      const params = new URLSearchParams();
      if (selectedFaculty !== 'all') params.append('facultad_zona', selectedFaculty);
      const res2 = await api<{nodes: TopologyNode[]; links: any[]; stats: TopologyStats}>(`/topology?${params.toString()}`);
      setData({nodes: res2.nodes, links: res2.links, stats: res2.stats});
      setTimeout(() => runForceLayout(res2.nodes, res2.links), 100);
    } catch (e) {
      setError('Error actualizando topología: ' + (e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  // Force-directed layout using simple physics simulation
  function runForceLayout(nodes: TopologyNode[], links: any[]) {
    if (!nodes.length) return;
    
    const width = dimensions.width;
    const height = dimensions.height;
    const centerX = width / 2;
    const centerY = height / 2;
    
    // Inicializar posiciones si no existen
    let pos: Record<string, {x: number; y: number; vx: number; vy: number}> = {};
    nodes.forEach((n, i) => {
      const existing = positions[n.id];
      pos[n.id] = existing ? {x: existing.x, y: existing.y, vx: 0, vy: 0} : 
        {x: centerX + (Math.random() - 0.5) * 200, y: centerY + (Math.random() - 0.5) * 200, vx: 0, vy: 0};
    });
    
    // Agrupar por facultad para layout jerárquico
    const facultyGroups: Record<string, TopologyNode[]> = {};
    nodes.forEach(n => {
      if (!facultyGroups[n.facultad_zona]) facultyGroups[n.facultad_zona] = [];
      facultyGroups[n.facultad_zona].push(n);
    });
    
    // Layout por facultades
    const facultiesList = Object.keys(facultyGroups);
    const angleStep = (2 * Math.PI) / Math.max(1, facultiesList.length);
    const radius = Math.min(width, height) * 0.35;
    
    facultiesList.forEach((faculty, i) => {
      const group = facultyGroups[faculty];
      const groupAngle = i * angleStep;
      const groupCenterX = centerX + Math.cos(groupAngle) * radius;
      const groupCenterY = centerY + Math.sin(groupAngle) * radius;
      
      group.forEach((n, j) => {
        const nodeAngle = (j / Math.max(1, group.length)) * 2 * Math.PI;
        const nodeRadius = 80 + group.length * 10;
        const targetX = groupCenterX + Math.cos(nodeAngle) * nodeRadius;
        const targetY = groupCenterY + Math.sin(nodeAngle) * nodeRadius;
        
        if (pos[n.id]) {
          pos[n.id].x += (targetX - pos[n.id].x) * 0.3;
          pos[n.id].y += (targetY - pos[n.id].y) * 0.3;
        }
      });
    });
    
    // Aplicar fuerzas de repulsión y atracción (simplificado)
    for (let iter = 0; iter < 50; iter++) {
      // Repulsión entre nodos
      Object.keys(pos).forEach(idA => {
        Object.keys(pos).forEach(idB => {
          if (idA >= idB) return;
          const a = pos[idA];
          const b = pos[idB];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const dist = Math.sqrt(dx * dx + dy * dy) || 1;
          const force = 5000 / (dist * dist);
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx += fx * 0.01;
          a.vy += fy * 0.01;
          b.vx -= fx * 0.01;
          b.vy -= fy * 0.01;
        });
      });
      
      // Atracción por enlaces
      data?.links.forEach(link => {
        const a = pos[link.source];
        const b = pos[link.target];
        if (a && b) {
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          const dist = Math.sqrt(dx * dx + dy * dy) || 1;
          const force = (dist - 150) * 0.01;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx += fx;
          a.vy += fy;
          b.vx -= fx;
          b.vy -= fy;
        }
      });
      
      // Aplicar velocidades y amortiguación
      Object.keys(pos).forEach(id => {
        const p = pos[id];
        p.x += p.vx;
        p.y += p.vy;
        p.vx *= 0.85;
        p.vy *= 0.85;
        // Mantener dentro de límites
        p.x = Math.max(50, Math.min(dimensions.width - 50, p.x));
        p.y = Math.max(50, Math.min(dimensions.height - 50, p.y));
      });
    }
    
    // Convertir a formato final
    const finalPos: Record<string, {x: number; y: number}> = {};
    Object.keys(pos).forEach(id => {
      finalPos[id] = {x: pos[id].x, y: pos[id].y};
    });
    setPositions(finalPos);
  }

  // Calcular nodos filtrados
  const filteredNodes = useMemo(() => {
    if (!data) return [];
    return data.nodes.filter(n => {
      if (!showUnmanaged && n.unmanaged) return false;
      if (searchQuery && !n.hostname.toLowerCase().includes(searchQuery.toLowerCase()) && 
          !n.ip.includes(searchQuery) && !n.marca.toLowerCase().includes(searchQuery.toLowerCase())) {
        return false;
      }
      return true;
    });
  }, [data, searchQuery, showUnmanaged]);

  const filteredLinks = useMemo(() => {
    if (!data) return [];
    const validNodeIds = new Set(filteredNodes.map(n => n.id));
    return data.links.filter(l => validNodeIds.has(l.source) && validNodeIds.has(l.target));
  }, [data, filteredNodes]);

  // Handlers para zoom/pan
  const handleWheel = useCallback((e: React.WheelEvent) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    setTransform(t => ({
      ...t,
      scale: Math.max(0.1, Math.min(5, t.scale * delta))
    }));
  }, []);

  const handleMouseDown = useCallback((e: React.MouseEvent) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest('.node, .link, .detail-panel')) return;
    setIsDragging(true);
    dragStart.current = {x: e.clientX, y: e.clientY};
  }, []);

  const handleMouseMove = useCallback((e: React.MouseEvent) => {
    if (!isDragging) return;
    const dx = e.clientX - dragStart.current.x;
    const dy = e.clientY - dragStart.current.y;
    setTransform(t => ({...t, x: t.x + dx, y: t.y + dy}));
    dragStart.current = {x: e.clientX, y: e.clientY};
  }, [isDragging]);

  const handleMouseUp = useCallback(() => {
    setIsDragging(false);
  }, [isDragging]);

  const handleResize = useCallback(() => {
    if (containerRef.current) {
      setDimensions({
        width: containerRef.current.clientWidth,
        height: containerRef.current.clientHeight
      });
    }
  }, []);

  useEffect(() => {
    handleResize();
    window.addEventListener('resize', handleResize);
    window.addEventListener('mouseup', handleMouseUp);
    return () => {
      window.removeEventListener('resize', handleResize);
      window.removeEventListener('mouseup', handleMouseUp);
    };
  }, [handleResize, handleMouseUp]);

  useEffect(() => {
    loadFaculties();
    loadTopology();
  }, []);

  useEffect(() => {
    loadTopology();
  }, [selectedFaculty]);

  const handleNodeClick = (node: TopologyNode, e: React.MouseEvent) => {
    e.stopPropagation();
    setSelectedNode(node);
    setSelectedLink(null);
    setDetailOpen(true);
  };

  const handleLinkClick = (link: any, e: React.MouseEvent) => {
    e.stopPropagation();
    setSelectedLink(link);
    setSelectedNode(null);
    setDetailOpen(true);
  };

  const closeDetail = () => {
    setDetailOpen(false);
    setSelectedNode(null);
    setSelectedLink(null);
  };

  const registerExternalNode = async (node: TopologyNode) => {
    if (!node.unmanaged) return;
    // Redirigir a la página de creación de equipo con datos pre-rellenados
    // TODO: Implementar navegación a formulario con prefill
    setNotice('Funcionalidad de registro de vecino externo próximamente');
  };

  const resetView = () => {
    setTransform({x: 0, y: 0, scale: 1});
  };

  const zoomIn = () => setTransform(t => ({...t, scale: Math.min(5, t.scale * 1.2)}));
  const zoomOut = () => setTransform(t => ({...t, scale: Math.max(0.1, t.scale / 1.2)}));

  // Colores por tipo y estado
  const getNodeColor = (node: TopologyNode) => {
    if (node.unmanaged) return '#94a3b8'; // gris para no gestionados
    if (node.estado === 'down') return '#ef4444';
    if (node.estado === 'unknown') return '#f59e0b';
    if (node.tipo === 'switch') return '#0d9488';
    if (node.tipo === 'ap') return '#2563eb';
    return '#64748b';
  };

  const getLinkColor = (link: any) => {
    if (link.estado === 'down') return '#ef4444';
    return link.protocol === 'LLDP' ? '#0d9488' : '#7c3aed';
  };

  const getLinkStyle = (link: any) => {
    const sourcePos = positions[link.source];
    const targetPos = positions[link.target];
    if (!sourcePos || !targetPos) return {display: 'none'};
    
    const dx = targetPos.x - sourcePos.x;
    const dy = targetPos.y - sourcePos.y;
    const distance = Math.sqrt(dx * dx + dy * dy);
    const angle = Math.atan2(dy, dx) * 180 / Math.PI;
    const x = sourcePos.x + dx / 2;
    const y = sourcePos.y + dy / 2;
    
    return {
      position: 'absolute',
      left: x - distance / 2,
      top: y - 2,
      width: distance,
      height: 4,
      transform: `rotate(${angle}deg)`,
      transformOrigin: '0 50%',
      pointerEvents: 'none',
    };
  };

  if (loading && !data) {
    return (
      <div className="topology-loading">
        <Loader2 size={48} className="spin" />
        <p>Cargando topología de red...</p>
      </div>
    );
  }

  return (
    <div className="topology-page">
      <div className="card equipment-panel">
        <div className="card-heading">
          <div>
            <h3><Network size={22} /> Topología de Red</h3>
            <p>Visualización automática de enlaces LLDP/CDP entre equipos.</p>
          </div>
          <div className="equipment-heading-actions topology-toolbar">
            <select
              value={selectedFaculty}
              onChange={e => setSelectedFaculty(e.target.value)}
              className="filter-select"
              style={{minWidth: '200px'}}
            >
              <option value="all">Todas las facultades / zonas</option>
              {faculties.map(f => <option key={f} value={f}>{f}</option>)}
            </select>
            <input
              type="text"
              placeholder="Buscar equipo..."
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
              className="filter-search"
              style={{width: '200px'}}
            />
            <label className="checkbox topology-neighbors-toggle">
              <input type="checkbox" checked={showUnmanaged} onChange={e => setShowUnmanaged(e.target.checked)}/>
              <span>Ver vecinos no registrados</span>
            </label>
            <button className="btn secondary" onClick={refreshTopology} disabled={loading}>
              <RefreshCw size={16} className={loading ? 'spin' : ''} />
              Actualizar
            </button>
            <button className="btn secondary" onClick={resetView} title="Restablecer vista">
              <Home size={16} />
            </button>
            <button className="btn secondary" onClick={zoomIn} title="Acercar">
              <ZoomIn size={16} />
            </button>
            <button className="btn secondary" onClick={zoomOut} title="Alejar">
              <ZoomOut size={16} />
            </button>
          </div>
        </div>
        {error && <div className="error equipment-message" role="alert">{error}</div>}
        {notice && <p className="equipment-notice" role="status">{notice}</p>}
        
        <div className="topology-stats" style={{display: 'flex', gap: '16px', marginBottom: '16px', flexWrap: 'wrap'}}>
          <div className="stat-card green"><CheckCircle2 size={20} /><div><strong>{data?.stats.total_nodes || 0}</strong><small>Nodos totales</small></div></div>
          <div className="stat-card blue"><Network size={20} /><div><strong>{data?.stats.total_links || 0}</strong><small>Enlaces</small></div></div>
          <div className="stat-card amber"><AlertTriangle size={20} /><div><strong>{data?.stats.unmanaged_neighbors || 0}</strong><small>Vecinos no registrados</small></div></div>
          <div className="stat-card slate"><Building2 size={20} /><div><strong>{Object.keys(data?.stats.by_faculty || {}).length}</strong><small>Facultades/Zonas</small></div></div>
        </div>

        <div className="topology-canvas-container" ref={containerRef} onWheel={handleWheel} onMouseDown={handleMouseDown} onMouseMove={handleMouseMove} style={{touchAction: 'none'}}>
          <div 
            className="topology-canvas" 
            style={{
              transform: `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`,
              transformOrigin: '0 0',
              width: dimensions.width,
              height: dimensions.height,
            }}
          >
            <svg width={dimensions.width} height={dimensions.height} style={{display: 'block', overflow: 'visible'}}>
            {/* Enlaces */}
            {filteredLinks.map((link, i) => {
              const sourcePos = positions[link.source];
              const targetPos = positions[link.target];
              if (!sourcePos || !targetPos) return null;
              
              const dx = targetPos.x - sourcePos.x;
              const dy = targetPos.y - sourcePos.y;
              const distance = Math.sqrt(dx * dx + dy * dy);
              const angle = Math.atan2(dy, dx);
              const midX = sourcePos.x + dx / 2;
              const midY = sourcePos.y + dy / 2;
              const color = getLinkColor(link);
              
              return (
                <g key={`link-${i}`} onClick={e => handleLinkClick(link, e)}>
                  <line
                    x1={sourcePos.x}
                    y1={sourcePos.y}
                    x2={targetPos.x}
                    y2={targetPos.y}
                    stroke={link.estado === 'down' ? '#ef4444' : (link.protocol === 'LLDP' ? '#0d9488' : '#7c3aed')}
                    strokeWidth={link.estado === 'down' ? 3 : 2}
                    strokeDasharray={link.estado === 'down' ? '8,4' : 'none'}
                    style={{cursor: 'pointer', filter: 'drop-shadow(0 1px 2px rgba(0,0,0,0.1))'}}
                  />
                  {/* Flecha direccional */}
                  <polygon
                    points={`${targetPos.x - 10 * Math.cos(angle) + 5 * Math.sin(angle)},${targetPos.y - 10 * Math.sin(angle) - 5 * Math.cos(angle)} ${targetPos.x},${targetPos.y} ${targetPos.x - 10 * Math.cos(angle) - 5 * Math.sin(angle)},${targetPos.y - 10 * Math.sin(angle) + 5 * Math.cos(angle)}`}
                    fill={link.estado === 'down' ? '#ef4444' : (link.protocol === 'LLDP' ? '#0d9488' : '#7c3aed')}
                  />
                  {/* Etiqueta del enlace */}
                  <text
                    x={(sourcePos.x + targetPos.x) / 2}
                    y={(sourcePos.y + targetPos.y) / 2 - 8}
                    textAnchor="middle"
                    fontSize="10"
                    fill="#64748b"
                    fontWeight="500"
                    pointerEvents="none"
                  >
                    {link.protocol} · {link.local_port} ↔ {link.remote_port}
                  </text>
                </g>
              );
            })}
            
            {/* Nodos */}
            {filteredNodes.map(node => {
              const pos = positions[node.id];
              if (!pos) return null;
              
              const color = getNodeColor(node);
              const isSelected = selectedNode?.id === node.id;
              
              return (
                <g key={node.id} onClick={e => handleNodeClick(node, e)} style={{cursor: 'pointer'}}>
                  <circle
                    cx={pos.x}
                    cy={pos.y}
                    r={node.tipo === 'switch' ? 22 : node.tipo === 'ap' ? 18 : 16}
                    fill={node.unmanaged ? '#e2e8f0' : 'white'}
                    stroke={color}
                    strokeWidth={isSelected ? 4 : 2}
                    strokeDasharray={node.unmanaged ? '6,4' : 'none'}
                    style={{
                      cursor: 'pointer',
                      filter: isSelected ? 'drop-shadow(0 0 8px ' + color + ')' : 'drop-shadow(0 2px 4px rgba(0,0,0,0.1))',
                      transition: 'all 0.2s'
                    }}
                  />
                  {/* Icono según tipo */}
                  {node.tipo === 'switch' && (
                    <g transform={`translate(${pos.x - 10}, ${pos.y - 10})`}>
                      <rect x="0" y="0" width="20" height="20" rx="3" fill={color} opacity="0.15"/>
                      <Server size={14} x={3} y={3} fill={color} />
                    </g>
                  )}
                  {node.tipo === 'ap' && (
                    <g transform={`translate(${pos.x - 9}, ${pos.y - 9})`}>
                      <circle cx="9" cy="9" r="9" fill={color} opacity="0.15"/>
                      <Wifi size={12} x={3} y={3} fill={color} />
                    </g>
                  )}
                  {node.tipo === 'external' && (
                    <g transform={`translate(${pos.x - 9}, ${pos.y - 9})`}>
                      <circle cx="9" cy="9" r="9" fill="#94a3b8" opacity="0.15"/>
                      <HelpCircle size={12} x={3} y={3} fill="#94a3b8" />
                    </g>
                  )}
                  {node.estado === 'down' && (
                    <circle
                      cx={pos.x + 18}
                      cy={pos.y - 18}
                      r={8}
                      fill="#ef4444"
                      stroke="white"
                      strokeWidth={2}
                    >
                      <title>Equipo caído</title>
                    </circle>
                  )}
                  {node.unmanaged && (
                    <circle
                      cx={pos.x - 18}
                      cy={pos.y - 18}
                      r={8}
                      fill="#f59e0b"
                      stroke="white"
                      strokeWidth={2}
                    >
                      <title>Vecino no registrado</title>
                    </circle>
                  )}
                  {/* Etiqueta */}
                  <text
                    x={pos.x}
                    y={pos.y + (node.tipo === 'switch' ? 30 : 26)}
                    textAnchor="middle"
                    fontSize="11"
                    fontWeight={isSelected ? '600' : '400'}
                    fill={node.unmanaged ? '#64748b' : '#1e293b'}
                    pointerEvents="none"
                    style={{userSelect: 'none'}}
                  >
                    {node.hostname.length > 20 ? node.hostname.substring(0, 18) + '…' : node.hostname}
                  </text>
                  <text
                    x={pos.x}
                    y={pos.y + (node.tipo === 'switch' ? 42 : 38)}
                    textAnchor="middle"
                    fontSize="9"
                    fill="#94a3b8"
                    pointerEvents="none"
                    style={{userSelect: 'none'}}
                  >
                    {node.ip}
                  </text>
                </g>
              );
            })}
            </svg>
          </div>
          
          {/* Leyenda (siempre dentro del lienzo, nunca bajo el sidebar) */}
          <div className="topology-legend" role="note" aria-label="Leyenda de la topología">
            <span className="legend-item"><i className="legend-dot switch"/>Switch</span>
            <span className="legend-item"><i className="legend-dot ap"/>Access Point</span>
            <span className="legend-item"><i className="legend-dot unmanaged"/>No registrado</span>
            <span className="legend-item"><i className="legend-dot down"/>Caído</span>
            <span className="legend-separator" aria-hidden="true"/>
            <span className="legend-item"><i className="legend-line lldp"/>LLDP</span>
            <span className="legend-item"><i className="legend-line cdp"/>CDP</span>
            <span className="legend-item"><i className="legend-line down"/>Enlace caído</span>
          </div>
        </div>
        
        {/* Panel de detalle lateral */}
        {detailOpen && (selectedNode || selectedLink) && (
          <div className="modal-backdrop" onClick={closeDetail}>
            <section className="modal equipment-modal detail-panel" role="dialog" aria-modal="true" aria-label={selectedNode ? `Detalle de ${selectedNode.hostname}` : 'Detalle de enlace'}>
              <div className="card-heading">
                <h2>{selectedNode ? <><Server size={18} className={selectedNode.tipo === 'switch' ? 'switch-icon' : 'ap-icon'} /> {selectedNode.hostname}</> : <><Network size={18} /> Detalle de enlace</>}</h2>
                <button className="icon-button" onClick={closeDetail} aria-label="Cerrar">×</button>
              </div>
              <div className="equipment-modal-body">
                {selectedNode && (
                  <div>
                    <div style={{display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: '12px'}}>
                      <label><strong>Hostname:</strong> <span>{selectedNode.hostname}</span></label>
                      <label><strong>IP:</strong> <span>{selectedNode.ip}</span></label>
                      <label><strong>Tipo:</strong> <span>{selectedNode.tipo === 'switch' ? 'Switch' : selectedNode.tipo === 'ap' ? 'Access Point' : selectedNode.tipo === 'controller' ? 'Controlador' : 'Externo'}</span></label>
                      <label><strong>Marca:</strong> <span>{selectedNode.marca || '—'}</span></label>
                      <label><strong>Facultad/Zona:</strong> <span>{selectedNode.facultad_zona}</span></label>
                      <label><strong>Estado:</strong> <span className={selectedNode.estado === 'up' ? 'status-badge up' : selectedNode.estado === 'down' ? 'status-badge down' : 'status-badge'}>{selectedNode.estado === 'up' ? 'Activo' : selectedNode.estado === 'down' ? 'Caído' : 'Desconocido'}</span></label>
                      {selectedNode.unmanaged && <label style={{gridColumn: '1/-1'}}><strong>Vecino no registrado:</strong> <span className="status-badge" style={{background: '#fef3c7', color: '#92400e'}}>No registrado en inventario</span></label>}
                    </div>
                    {selectedNode.unmanaged && (
                      <div style={{marginTop: '16px', padding: '12px', background: '#fef3c7', borderRadius: '8px', border: '1px solid #f59e0b'}}>
                        <strong>⚠ Este equipo fue detectado vía LLDP/CDP pero no está registrado en el inventario.</strong>
                        <button className="btn primary" style={{marginTop: '8px'}} onClick={() => registerExternalNode(selectedNode!)}>Registrar en inventario</button>
                      </div>
                    )}
                    <div style={{marginTop: '16px', display: 'flex', gap: '8px', justifyContent: 'flex-end'}}>
                      <button className="btn secondary" onClick={closeDetail}>Cerrar</button>
                    </div>
                  </div>
                )}
                {selectedLink && (
                  <div>
                    <div style={{display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: '12px'}}>
                      <label><strong>Protocolo:</strong> <span className={selectedLink.protocol === 'LLDP' ? 'status-badge up' : 'status-badge'} style={{background: selectedLink.protocol === 'LLDP' ? '#d1fae5' : '#ede9fe', color: selectedLink.protocol === 'LLDP' ? '#065f46' : '#5b21b6'}}>{selectedLink.protocol}</span></label>
                      <label><strong>Estado:</strong> <span className={selectedLink.estado === 'up' ? 'status-badge up' : 'status-badge down'}>{selectedLink.estado === 'up' ? 'Activo' : 'Caído'}</span></label>
                      <label><strong>Puerto local:</strong> <span>{selectedLink.local_port}</span></label>
                      <label><strong>Puerto remoto:</strong> <span>{selectedLink.remote_port}</span></label>
                    </div>
                    <div style={{marginTop: '16px', display: 'flex', gap: '8px', justifyContent: 'flex-end'}}>
                      <button className="btn secondary" onClick={closeDetail}>Cerrar</button>
                    </div>
                  </div>
                )}
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}