import { addEdge, ReactFlow, Background, Controls, MiniMap, useNodesState, useEdgesState } from '@xyflow/react';
import type { Connection, Edge, ReactFlowInstance } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { useCallback, useEffect, useMemo, useRef, useState, type FocusEvent } from 'react';
import { statusColors } from '../constants/status';
import { layoutTasks } from '../layout/dagreLayout';
import type { Task, TaskStatus } from '../types/task';
import { TaskNode } from './TaskNode';

const nodeTypes = { taskNode: TaskNode };
const fitOptions = { padding: 0.18, maxZoom: 1 };

interface Props {
  tasks: Task[];
  runId?: string;
  selectedId?: string | null;
  editingDisabled?: boolean;
  onNodeClick?: (task: Task) => void;
  onDraftChange: (draft: Task[]) => void;
}

interface SavedPosition {
  id: string;
  position: { x: number; y: number };
}

function layoutKey(runId?: string): string {
  return `dag-layout:${runId || 'default'}`;
}

function readPositions(runId?: string): Map<string, SavedPosition['position']> {
  try {
    const raw = localStorage.getItem(layoutKey(runId));
    const parsed: SavedPosition[] = raw ? JSON.parse(raw) : [];
    return new Map(parsed.filter((item) => item && item.id && item.position).map((item) => [item.id, item.position]));
  } catch {
    return new Map();
  }
}

/** 加入 source → target 后是否形成环（含自连）。 */
function wouldCycle(tasks: Task[], source: string, target: string): boolean {
  if (source === target) return true;
  const downstream = new Map<string, string[]>();
  tasks.forEach((task) => {
    (task.depends_on || []).forEach((dep) => {
      downstream.set(dep, [...(downstream.get(dep) || []), task.task_id]);
    });
  });
  const stack = [target];
  const seen = new Set<string>();
  while (stack.length) {
    const id = stack.pop() as string;
    if (id === source) return true;
    if (seen.has(id)) continue;
    seen.add(id);
    stack.push(...(downstream.get(id) || []));
  }
  return false;
}

function nextTaskId(tasks: Task[]): string {
  const used = new Set(tasks.map((task) => task.task_id));
  let index = tasks.length + 1;
  while (used.has(`T${index}`)) index += 1;
  return `T${index}`;
}

export function TaskGraph({ tasks: draft, runId, selectedId, editingDisabled, onNodeClick, onDraftChange }: Props) {
  const [toast, setToast] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [newGoal, setNewGoal] = useState('');
  const [newDeps, setNewDeps] = useState('');
  const [contextMenu, setContextMenu] = useState<{ id: string; x: number; y: number } | null>(null);
  const flow = useRef<ReactFlowInstance | null>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const userMoved = useRef(false);
  const setFlow = useCallback((instance: ReactFlowInstance) => { flow.current = instance; }, []);
  useEffect(() => {
    if (!canvas.current) return;
    // 进度条、故障提示和详情面板会改变画布大小。手动移动视图后保留用户的位置。
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!userMoved.current) void flow.current?.fitView(fitOptions);
      });
    });
    observer.observe(canvas.current);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, []);
  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(() => setToast(null), 2600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const draftSignature = draft.map((task) => task.task_id).sort().join(',');
  // 只在任务 id 集合变化时重算布局：拖动、选中、连线都不能覆盖用户位置。
  // oxlint-disable-next-line react-hooks/exhaustive-deps
  const { nodes: layoutedNodes } = useMemo(() => layoutTasks(draft), [draftSignature]);
  const derivedEdges = useMemo<Edge[]>(
    () => draft.flatMap((task) => (task.depends_on || [])
      .filter((dep) => draft.some((item) => item.task_id === dep))
      .map((dep) => ({ id: `${dep}-${task.task_id}`, source: dep, target: task.task_id, type: 'smoothstep' }))),
    [draft],
  );

  const [nodes, setNodes, onNodesChange] = useNodesState(layoutedNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(derivedEdges);

  useEffect(() => {
    const saved = readPositions(runId);
    setNodes((previous) => {
      const oldPositions = new Map(previous.map((node) => [node.id, node.position]));
      return layoutedNodes.map((node) => {
        const task = draft.find((item) => item.task_id === node.id) || (node.data as { task: Task }).task;
        return {
          ...node,
          position: saved.get(node.id) || oldPositions.get(node.id) || node.position,
          selected: node.id === selectedId,
          data: { ...node.data, task },
        };
      });
    });
  }, [layoutedNodes, draft, selectedId, runId, setNodes]);

  useEffect(() => {
    setEdges(derivedEdges);
  }, [derivedEdges, setEdges]);

  const savePositions = useCallback((dragged?: { id: string; position: { x: number; y: number } }) => {
    const payload: SavedPosition[] = nodes.map((node) => ({
      id: node.id,
      position: node.id === dragged?.id ? dragged.position : node.position,
    }));
    try {
      localStorage.setItem(layoutKey(runId), JSON.stringify(payload));
    } catch {
      setToast('浏览器存储不可用，本次拖动仅在当前页面有效');
    }
  }, [nodes, runId]);

  const onConnect = useCallback((connection: Connection) => {
    const source = connection.source;
    const target = connection.target;
    if (!source || !target) return;
    if (wouldCycle(draft, source, target)) {
      setToast(source === target ? '不能连接自身' : '会形成环，已拒绝该连线');
      return;
    }
    const next = draft.map((task) => task.task_id === target
      ? { ...task, depends_on: [...(task.depends_on || []), source] }
      : task);
    onDraftChange(next);
    setEdges((current) => addEdge({ ...connection, type: 'smoothstep' }, current));
  }, [draft, onDraftChange, setEdges]);

  const deleteTask = useCallback((id: string) => {
    const downstream = draft.filter((task) => (task.depends_on || []).includes(id));
    if (downstream.length) {
      setToast(`请先断开下游依赖：${downstream.map((task) => task.task_id).join('、')}`);
      return;
    }
    onDraftChange(draft.filter((task) => task.task_id !== id));
    setContextMenu(null);
    setToast(`已删除任务 ${id}`);
  }, [draft, onDraftChange]);

  const createTask = useCallback(() => {
    const id = nextTaskId(draft);
    if (!newGoal.trim()) {
      setToast('请填写任务目标');
      return;
    }
    const deps = newDeps.split(/[,，\s]+/).map((item) => item.trim()).filter(Boolean);
    const missing = deps.find((dep) => !draft.some((task) => task.task_id === dep));
    if (missing) {
      setToast(`依赖任务不存在：${missing}`);
      return;
    }
    const template = draft.find((task) => !task.node_type || task.node_type === 'task');
    const task: Task = {
      ...(template || {} as Task),
      task_id: id,
      goal: newGoal.trim(),
      depends_on: deps,
      status: 'PENDING',
      assignee: template?.assignee || '未分配',
      spec_version: template?.spec_version || '',
      contract_version: template?.contract_version || '',
      input_snapshot: template?.input_snapshot || '',
      attempt_id: 0,
      retry_count: 0,
      node_type: 'task',
      removed: false,
      write_scope: [],
      outputs: [],
      planned_outputs: [],
      evidence: [],
      objections: [],
      attempts: [],
    };
    onDraftChange([...draft, task]);
    onNodeClick?.(task);
    setNewGoal('');
    setNewDeps('');
    setAdding(false);
    setToast(`已新增任务 ${id}`);
  }, [draft, newDeps, newGoal, onDraftChange, onNodeClick]);

  function revealFocusedEdge(event: FocusEvent<HTMLDivElement>) {
    const edge = event.target;
    const instance = flow.current;
    if (!instance || !edge.matches('.react-flow__edge:focus-visible')) return;

    const path = edge.querySelector<SVGPathElement>('.react-flow__edge-path');
    const matrix = path?.getScreenCTM();
    const viewport = edge.closest('.react-flow')?.getBoundingClientRect();
    if (!path || !matrix || !viewport) return;

    const midpoint = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(matrix);
    if (midpoint.x >= viewport.left && midpoint.x <= viewport.right
      && midpoint.y >= viewport.top && midpoint.y <= viewport.bottom) return;

    const center = instance.screenToFlowPosition(midpoint, { snapToGrid: false });
    void instance.setCenter(center.x, center.y, { zoom: instance.getZoom() });
  }

  return (
    <div style={{ width: '100%', height: '100%', display: 'flex', flexDirection: 'column', position: 'relative' }}>
      <div className="plan-edit-toolbar" style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '4px 8px', flexWrap: 'wrap' }}>
        <button type="button" disabled={editingDisabled} onClick={() => setAdding((value) => !value)}>{adding ? '取消' : '新增任务'}</button>
        <button type="button" disabled={editingDisabled || !selectedId} onClick={() => selectedId && deleteTask(selectedId)}>删除选中</button>
        <span className="plan-edit-hint">拖动节点保存位置 · 从右侧连接点拖到左侧建立依赖 · 右键删除</span>
        {adding && (
          <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input value={newGoal} onChange={(event) => setNewGoal(event.target.value)} placeholder="任务目标" aria-label="新任务目标" />
            <input value={newDeps} onChange={(event) => setNewDeps(event.target.value)} placeholder="依赖（逗号分隔）" aria-label="新任务依赖" style={{ width: 140 }} />
            <button type="button" disabled={editingDisabled} onClick={createTask}>确认新增</button>
          </span>
        )}
      </div>
      <div ref={canvas} style={{ flex: 1, minHeight: 0 }} onFocusCapture={revealFocusedEdge}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodesConnectable={!editingDisabled}
          deleteKeyCode={editingDisabled ? null : undefined}
          onInit={setFlow}
          onMoveStart={(event) => { if (event) userMoved.current = true; }}
          onNodeDragStart={() => { userMoved.current = true; }}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onEdgesDelete={editingDisabled ? undefined : (removed) => {
            const removedIds = new Set(removed.map((edge) => edge.id));
            onDraftChange(draft.map((task) => ({
              ...task,
              depends_on: (task.depends_on || []).filter((dep) => !removedIds.has(`${dep}-${task.task_id}`)),
            })));
          }}
          onConnect={editingDisabled ? undefined : onConnect}
          onNodeDragStop={(_, node) => savePositions(node)}
          onNodeContextMenu={(event, node) => {
            event.preventDefault();
            setContextMenu({ id: node.id, x: event.clientX, y: event.clientY });
          }}
          onPaneClick={() => setContextMenu(null)}
          nodeTypes={nodeTypes}
          fitView
          minZoom={0.2}
          fitViewOptions={fitOptions}
          proOptions={{ hideAttribution: true }}
          onNodeClick={(_, node) => {
            const clicked = draft.find((t) => t.task_id === node.id);
            if (clicked && onNodeClick) onNodeClick(clicked);
          }}
        >
          <Background gap={18} size={1} color="var(--border)" />
          <Controls showInteractive={false} />
          {nodes.length > 5 && <MiniMap
            style={{ width: 130, height: 86 }}
            pannable
            zoomable
            nodeColor={(node) => {
              const status = (node.data as { task?: { status?: TaskStatus } })?.task?.status;
              return status ? statusColors[status] : 'var(--border-strong)';
            }}
            className="plan-minimap"
          />}
        </ReactFlow>
      </div>
      {contextMenu && !editingDisabled && (
        <div className="plan-context-menu" style={{ left: contextMenu.x, top: contextMenu.y }}>
          <button type="button" onClick={() => deleteTask(contextMenu.id)}>删除 {contextMenu.id}</button>
        </div>
      )}
      {toast && <div className="plan-edit-toast" role="status">{toast}</div>}
    </div>
  );
}
