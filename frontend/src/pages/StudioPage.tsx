import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Badge,
  Button,
  Collapse,
  ConfigProvider,
  Divider,
  Empty,
  Input,
  InputNumber,
  Layout,
  Modal,
  Select,
  Space,
  Switch,
  Tag,
  Tooltip,
  Typography,
  Upload,
  message,
} from 'antd';
import {
  AimOutlined,
  ApartmentOutlined,
  BranchesOutlined,
  CheckCircleOutlined,
  CloseOutlined,
  ClockCircleOutlined,
  EditOutlined,
  ExclamationCircleOutlined,
  FileDoneOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FormOutlined,
  HomeOutlined,
  LoadingOutlined,
  LogoutOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  MinusOutlined,
  PlusOutlined,
  PlayCircleOutlined,
  ReadOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SendOutlined,
  SettingOutlined,
  StopOutlined,
  ToolOutlined,
  UploadOutlined,
  UserOutlined,
} from '@ant-design/icons';
import type { Session } from '@supabase/supabase-js';
import type { UploadFile } from 'antd/es/upload/interface';
import ReactFlow, {
  applyNodeChanges,
  Background,
  BackgroundVariant,
  getNodesBounds,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  type Edge,
  type NodeChange,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from 'reactflow';
import { marked } from 'marked';
import { useNavigate, useSearchParams } from 'react-router-dom';
import 'reactflow/dist/style.css';
import { getArticleRun, upsertArticleRun } from '../services/history';
import { listArticleRunNodes, upsertArticleRunNode } from '../services/run-nodes';
import type { ArticleRunStatus, ArticleRunUpsertInput } from '../types/history';
import type { ArticleRunRecord } from '../types/history';
import type { ArticleRunNodeUpsertInput } from '../types/run-node';
import type { AppStatus, LogEntry, NodeData } from '../types';
import './StudioPage.css';

const { Header, Sider, Content } = Layout;
const { Text, Title } = Typography;
const { TextArea } = Input;

const REF_ITER_RE = /^refiner_iter(\d+)$/;
const VERIFY_ITER_RE = /^critic_verify_iter(\d+)$/;
const FINAL_NODE_ID = 'final';

const NODE_DEFINITIONS: Record<string, { name: string; icon: ReactNode; color: string; description: string }> = {
  planner: { name: '策划大纲', icon: <ReadOutlined />, color: '#2d8e77', description: '分析主题并生成结构化大纲' },
  writer: { name: '生成首稿', icon: <FormOutlined />, color: '#3c9f82', description: '根据大纲撰写首版草稿' },
  critic_plan: { name: '审稿任务单', icon: <FileSearchOutlined />, color: '#f08b24', description: '识别问题并产出任务单' },
  refiner: { name: '执行修改', icon: <ToolOutlined />, color: '#2fa66a', description: '按任务单执行逐轮修改' },
  critic_verify: { name: '验收修改', icon: <SafetyCertificateOutlined />, color: '#1e9b90', description: '逐轮验收并决定是否继续迭代' },
  guided: { name: '终稿改写', icon: <AimOutlined />, color: '#4aa47a', description: '融合多输入并形成终稿表达' },
  diagram: { name: '图示规划', icon: <ApartmentOutlined />, color: '#279f8a', description: '补充图示建议与可视化点位' },
  final: { name: '最终输出', icon: <FileDoneOutlined />, color: '#208f63', description: '输出可发布的最终 Markdown' },
};

interface NodeDetail {
  title: string;
  content: string;
  nodeId: string;
}

interface ThemeOption {
  id: string;
  name: string;
  description: string;
}

interface ModelConfigItem {
  id: string;
  name: string;
  provider: string;
  base_url: string;
  api_key: string;
  model: string;
}

interface AgentModelOption {
  key: string;
  label: string;
}

interface ModelPreset {
  key: string;
  label: string;
  name: string;
  provider: string;
  base_url: string;
  model: string;
}

interface ModelTestResult {
  ok: boolean;
  message: string;
  checked_at: number;
}

interface FlowCardData {
  nodeId: string;
  name: string;
  icon: ReactNode;
  color: string;
  description: string;
  status: NodeData['status'];
  message: string;
  iteration?: number;
  onOpen: (nodeId: string) => void;
}

const normalizeStatus = (status?: NodeData['status']): NodeData['status'] => {
  if (!status) {
    return 'pending';
  }
  return status;
};

const extractIteration = (nodeId: string): number | undefined => {
  const refMatch = nodeId.match(REF_ITER_RE);
  if (refMatch) {
    return Number(refMatch[1]);
  }
  const verifyMatch = nodeId.match(VERIFY_ITER_RE);
  if (verifyMatch) {
    return Number(verifyMatch[1]);
  }
  return undefined;
};

const getBaseNodeKey = (nodeId: string): string => {
  if (REF_ITER_RE.test(nodeId)) {
    return 'refiner';
  }
  if (VERIFY_ITER_RE.test(nodeId)) {
    return 'critic_verify';
  }
  return nodeId;
};

const getNodeStage = (nodeId: string): number => {
  if (nodeId === 'planner') {
    return 1;
  }
  if (nodeId === 'writer') {
    return 2;
  }
  if (nodeId === 'critic_plan') {
    return 3;
  }
  if (REF_ITER_RE.test(nodeId)) {
    return 4;
  }
  if (VERIFY_ITER_RE.test(nodeId)) {
    return 5;
  }
  if (nodeId === 'guided') {
    return 6;
  }
  if (nodeId === 'diagram') {
    return 7;
  }
  if (nodeId === 'final') {
    return 8;
  }
  return 99;
};

const getNodeExecutionRank = (nodeId: string): number => {
  if (nodeId === 'planner') {
    return 10;
  }
  if (nodeId === 'writer') {
    return 20;
  }
  if (nodeId === 'critic_plan') {
    return 30;
  }
  const refMatch = nodeId.match(REF_ITER_RE);
  if (refMatch) {
    const iter = Number(refMatch[1]);
    return 40 + iter * 2;
  }
  const verifyMatch = nodeId.match(VERIFY_ITER_RE);
  if (verifyMatch) {
    const iter = Number(verifyMatch[1]);
    return 41 + iter * 2;
  }
  if (nodeId === 'guided') {
    return 100;
  }
  if (nodeId === 'diagram') {
    return 110;
  }
  if (nodeId === 'final') {
    return 120;
  }
  return 999;
};

const getNodePosition = (nodeId: string): { x: number; y: number } => {
  const refMatch = nodeId.match(REF_ITER_RE);
  if (refMatch) {
    const iter = Number(refMatch[1]);
    return { x: 910, y: 130 + (iter - 1) * 170 };
  }

  const verifyMatch = nodeId.match(VERIFY_ITER_RE);
  if (verifyMatch) {
    const iter = Number(verifyMatch[1]);
    return { x: 1180, y: 130 + (iter - 1) * 170 };
  }

  const fixed: Record<string, { x: number; y: number }> = {
    planner: { x: 60, y: 240 },
    writer: { x: 330, y: 240 },
    critic_plan: { x: 600, y: 240 },
    guided: { x: 1460, y: 240 },
    diagram: { x: 1730, y: 140 },
    final: { x: 1730, y: 340 },
  };

  return fixed[nodeId] || { x: 60, y: 240 };
};

const inferNodeIdFromStepName = (stepName?: string): string => {
  if (!stepName) {
    return '';
  }

  const lower = stepName.toLowerCase();
  const iterMatch = stepName.match(/第\s*(\d+)\s*轮/) || stepName.match(/iter\s+(\d+)/i);
  const iter = iterMatch ? Number(iterMatch[1]) : undefined;
  if (stepName.includes('执行修改') || lower.includes('refiner')) {
    return typeof iter === 'number' ? `refiner_iter${iter}` : 'refiner_iter1';
  }
  if (stepName.includes('验收修改') || (lower.includes('critic') && lower.includes('verify'))) {
    return typeof iter === 'number' ? `critic_verify_iter${iter}` : 'critic_verify_iter1';
  }
  if (stepName.includes('策划') || lower.includes('planner')) {
    return 'planner';
  }
  if (stepName.includes('首稿') || lower.includes('writer')) {
    return 'writer';
  }
  if (stepName.includes('任务单') || lower.includes('critic') || lower.includes('plan')) {
    return 'critic_plan';
  }
  if (stepName.includes('终稿') || lower.includes('guided')) {
    return 'guided';
  }
  if (stepName.includes('图示') || lower.includes('diagram')) {
    return 'diagram';
  }
  if (stepName.includes('最终') || lower.includes('final')) {
    return 'final';
  }
  return '';
};

const getOutputTypeForNode = (nodeId: string): string | null => {
  if (REF_ITER_RE.test(nodeId)) {
    return 'refined';
  }
  if (VERIFY_ITER_RE.test(nodeId)) {
    return 'critique';
  }

  const map: Record<string, string> = {
    planner: 'outline',
    writer: 'draft',
    critic_plan: 'critique_plan',
    guided: 'guided',
    diagram: 'diagrams',
    final: 'final',
  };
  return map[nodeId] || null;
};

const NODE_STATUS_TEXT: Record<NodeData['status'], string> = {
  pending: '等待执行',
  running: '执行中',
  completed: '执行完成',
  waiting: '等待确认',
  skipped: '已跳过',
  error: '执行失败',
};

const AGENT_MODEL_OPTIONS: AgentModelOption[] = [
  { key: 'title', label: '标题生成' },
  { key: 'planner', label: 'Planner 大纲' },
  { key: 'writer', label: 'Writer 首稿' },
  { key: 'critic_plan', label: 'Critic 任务单' },
  { key: 'refiner', label: 'Refiner 修改' },
  { key: 'critic_verify', label: 'Critic 验收' },
  { key: 'guided', label: 'Guided 重写' },
  { key: 'diagram', label: 'Diagram 图示' },
];

const MODEL_SETTINGS_STORAGE_KEY = 'wechat_gen:model_settings:v1';

const MODEL_PRESETS: ModelPreset[] = [
  {
    key: 'deepseek_chat',
    label: 'DeepSeek Chat',
    name: 'DeepSeek 默认',
    provider: 'deepseek',
    base_url: 'https://api.deepseek.com',
    model: 'deepseek-chat',
  },
  {
    key: 'openai_gpt41mini',
    label: 'OpenAI GPT-4.1 mini',
    name: 'OpenAI GPT-4.1 mini',
    provider: 'openai',
    base_url: 'https://api.openai.com/v1',
    model: 'gpt-4.1-mini',
  },
  {
    key: 'qwen_plus_latest',
    label: 'Qwen Plus Latest',
    name: 'Qwen Plus',
    provider: 'dashscope',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-plus-latest',
  },
  {
    key: 'kimi_moonshot',
    label: 'Moonshot Kimi',
    name: 'Moonshot Kimi',
    provider: 'moonshot',
    base_url: 'https://api.moonshot.cn/v1',
    model: 'moonshot-v1-8k',
  },
];

const createModelConfigId = () => `cfg_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;

const createEmptyModelConfig = (): ModelConfigItem => ({
  id: createModelConfigId(),
  name: '',
  provider: '',
  base_url: '',
  api_key: '',
  model: '',
});

const createModelConfigFromPreset = (preset: ModelPreset, id?: string): ModelConfigItem => ({
  id: id || createModelConfigId(),
  name: preset.name,
  provider: preset.provider,
  base_url: preset.base_url,
  api_key: '',
  model: preset.model,
});

const normalizeModelConfigsStateInput = (input: unknown): ModelConfigItem[] => {
  if (!Array.isArray(input)) {
    return [];
  }
  return input
    .map((item, index) => {
      if (!item || typeof item !== 'object') {
        return null;
      }
      const raw = item as Record<string, unknown>;
      const id = String(raw.id || `cfg_${index + 1}`).trim();
      if (!id) {
        return null;
      }
      return {
        id,
        name: String(raw.name || '').trim(),
        provider: String(raw.provider || '').trim(),
        base_url: String(raw.base_url || '').trim(),
        api_key: String(raw.api_key || '').trim(),
        model: String(raw.model || raw.model_name || '').trim(),
      } as ModelConfigItem;
    })
    .filter((item): item is ModelConfigItem => Boolean(item));
};

const normalizeModelConfigsInput = (input: unknown): ModelConfigItem[] => {
  if (!Array.isArray(input)) {
    return [];
  }
  return input
    .map((item, index) => {
      if (!item || typeof item !== 'object') {
        return null;
      }
      const raw = item as Record<string, unknown>;
      const id = String(raw.id || `cfg_${index + 1}`).trim();
      const model = String(raw.model || raw.model_name || '').trim();
      if (!id || !model) {
        return null;
      }
      return {
        id,
        name: String(raw.name || id).trim() || id,
        provider: String(raw.provider || '').trim(),
        base_url: String(raw.base_url || '').trim(),
        api_key: String(raw.api_key || '').trim(),
        model,
      } as ModelConfigItem;
    })
    .filter((item): item is ModelConfigItem => Boolean(item));
};

const normalizeAgentModelsInput = (input: unknown): Record<string, string> => {
  if (!input || typeof input !== 'object') {
    return {};
  }
  const mapInput = input as Record<string, unknown>;
  const normalized: Record<string, string> = {};
  Object.entries(mapInput).forEach(([key, value]) => {
    const roleKey = key.trim().toLowerCase();
    const configId = String(value || '').trim();
    if (!roleKey || !configId) {
      return;
    }
    normalized[roleKey] = configId;
  });
  return normalized;
};

const ensureDefaultModelId = (configs: ModelConfigItem[], preferred?: string | null) => {
  if (configs.length === 0) {
    return '';
  }
  if (preferred && configs.some(item => item.id === preferred)) {
    return preferred;
  }
  return configs[0].id;
};

const getDefaultModelSettings = () => {
  const defaultConfig = createModelConfigFromPreset(MODEL_PRESETS[0], 'cfg_default');
  return {
    modelConfigs: [defaultConfig],
    defaultModelId: defaultConfig.id,
    agentModels: {} as Record<string, string>,
  };
};

const readModelSettingsFromStorage = () => {
  const fallback = getDefaultModelSettings();
  if (typeof window === 'undefined') {
    return fallback;
  }
  try {
    const raw = window.localStorage.getItem(MODEL_SETTINGS_STORAGE_KEY);
    if (!raw) {
      return fallback;
    }
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const modelConfigs = normalizeModelConfigsStateInput(parsed.model_configs);
    if (modelConfigs.length === 0) {
      return fallback;
    }
    const validIds = new Set(modelConfigs.map(item => item.id));
    const defaultModelId = ensureDefaultModelId(modelConfigs, String(parsed.default_model_id || ''));
    const agentModels = normalizeAgentModelsInput(parsed.agent_models);
    const filteredAgentModels: Record<string, string> = {};
    Object.entries(agentModels).forEach(([key, value]) => {
      if (validIds.has(value)) {
        filteredAgentModels[key] = value;
      }
    });
    return {
      modelConfigs,
      defaultModelId,
      agentModels: filteredAgentModels,
    };
  } catch {
    return fallback;
  }
};

const persistModelSettingsToStorage = (
  modelConfigs: ModelConfigItem[],
  defaultModelId: string,
  agentModels: Record<string, string>,
) => {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.setItem(
      MODEL_SETTINGS_STORAGE_KEY,
      JSON.stringify({
        model_configs: modelConfigs,
        default_model_id: defaultModelId,
        agent_models: agentModels,
      }),
    );
  } catch {
    // ignore storage quota / privacy mode errors
  }
};

const mapRunStatusToAppStatus = (status?: ArticleRunRecord['status']): AppStatus => {
  if (status === 'running') {
    return 'running';
  }
  if (status === 'waiting_for_input') {
    return 'waiting';
  }
  if (status === 'completed') {
    return 'completed';
  }
  if (status === 'stopped') {
    return 'stopped';
  }
  if (status === 'failed') {
    return 'error';
  }
  return 'idle';
};

const clampPosition = (pos: { x: number; y: number }) => {
  const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));
  return {
    x: clamp(pos.x, -4000, 6000),
    y: clamp(pos.y, -4000, 6000),
  };
};

const isValidCanvasPosition = (pos?: { x: number; y: number } | null) =>
  !!pos &&
  Number.isFinite(pos.x) &&
  Number.isFinite(pos.y) &&
  Math.abs(pos.x) <= 8000 &&
  Math.abs(pos.y) <= 8000;

const escapeHtml = (value: string): string =>
  value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');

const renderMarkdown = (content: string): string => {
  const parsed = marked.parse(escapeHtml(content || ''), {
    gfm: true,
    breaks: true,
  });
  return typeof parsed === 'string' ? parsed : '';
};

const basename = (pathLike?: string | null): string => {
  if (!pathLike) {
    return '';
  }
  const normalized = pathLike.replace(/\\/g, '/');
  const parts = normalized.split('/');
  return parts[parts.length - 1] || normalized;
};

const EMOJI_RE = /[✅⚠❌🚀▶🧭🧪ℹ⏳🔍🔎🧹📤🎨🖼]/g;
const sanitizeLogText = (value: string): string =>
  value.replace(EMOJI_RE, '').replace(/\uFE0F/g, '').replace(/\s{2,}/g, ' ').trim();

const getNodeStatusIcon = (status: NodeData['status']) => {
  if (status === 'running') {
    return <LoadingOutlined spin />;
  }
  if (status === 'completed') {
    return <CheckCircleOutlined />;
  }
  if (status === 'error') {
    return <ExclamationCircleOutlined />;
  }
  if (status === 'skipped') {
    return <StopOutlined />;
  }
  return <ClockCircleOutlined />;
};

const WorkflowNodeCard = ({ data }: NodeProps<FlowCardData>) => {
  return (
    <div className={`flow-node-card status-${data.status}`} onClick={() => data.onOpen(data.nodeId)}>
      <Handle type="target" position={Position.Left} />
      <div className="flow-node-header">
        <div className="flow-node-title-group">
          <span className="flow-node-icon" style={{ background: `${data.color}1A`, color: data.color }}>
            {data.icon}
          </span>
          <div>
            <div className="flow-node-title">{data.name}</div>
            <div className="flow-node-desc">{data.description}</div>
          </div>
        </div>
        <span className={`flow-node-status-dot dot-${data.status}`}>{getNodeStatusIcon(data.status)}</span>
      </div>
      <div className="flow-node-message">{data.message || '等待执行...'}</div>

      <div className="flow-node-badges">
        <Tag color={data.status === 'completed' ? 'success' : data.status === 'running' ? '#1f8f72' : 'default'}>
          {NODE_STATUS_TEXT[data.status]}
        </Tag>
        {typeof data.iteration === 'number' && <Tag color="#2f9a7f">第 {data.iteration} 轮</Tag>}
      </div>

      <Handle type="source" position={Position.Right} />
    </div>
  );
};

const nodeTypes = { workflowNode: WorkflowNodeCard };

const sortNodeIds = (nodeIds: string[]): string[] => {
  return [...nodeIds].sort((a, b) => {
    const stageDiff = getNodeStage(a) - getNodeStage(b);
    if (stageDiff !== 0) {
      return stageDiff;
    }
    const iterA = extractIteration(a) || 0;
    const iterB = extractIteration(b) || 0;
    if (iterA !== iterB) {
      return iterA - iterB;
    }
    return a.localeCompare(b);
  });
};

const buildEdges = (visibleNodesById: Record<string, NodeData>): Edge[] => {
  const nodeIds = Object.keys(visibleNodesById);
  const idSet = new Set(nodeIds);
  const edges: Edge[] = [];
  const edgeIdSet = new Set<string>();

  const addEdge = (source: string, target: string, label?: string) => {
    if (!idSet.has(source) || !idSet.has(target)) {
      return;
    }
    const id = `${source}->${target}`;
    if (edgeIdSet.has(id)) {
      return;
    }
    edgeIdSet.add(id);

    const targetStatus = normalizeStatus(visibleNodesById[target]?.status);
    const isTargetRunning = targetStatus === 'running';

    edges.push({
      id,
      source,
      target,
      label,
      animated: isTargetRunning,
      type: isTargetRunning ? 'smoothstep' : 'default',
      markerEnd: { type: MarkerType.ArrowClosed },
      style: isTargetRunning
        ? { stroke: '#2a9d75', strokeWidth: 2.2, strokeDasharray: '8 5' }
        : { stroke: '#8293aa', strokeWidth: 1.8 },
      labelStyle: { fill: '#516072', fontSize: 12 },
    });
  };

  addEdge('planner', 'writer');
  addEdge('writer', 'critic_plan');

  const refinerIters = nodeIds
    .map(id => id.match(REF_ITER_RE))
    .filter((m): m is RegExpMatchArray => Boolean(m))
    .map(m => Number(m[1]))
    .sort((a, b) => a - b);

  const verifyIters = nodeIds
    .map(id => id.match(VERIFY_ITER_RE))
    .filter((m): m is RegExpMatchArray => Boolean(m))
    .map(m => Number(m[1]))
    .sort((a, b) => a - b);

  refinerIters.forEach(iter => {
    const current = `refiner_iter${iter}`;
    if (iter === 1) {
      addEdge('critic_plan', current, '任务单');
      addEdge('writer', current, '首稿');
    } else {
      addEdge(`critic_verify_iter${iter - 1}`, current, '继续迭代');
      addEdge(`refiner_iter${iter - 1}`, current);
    }
  });

  verifyIters.forEach(iter => {
    const current = `critic_verify_iter${iter}`;
    addEdge(`refiner_iter${iter}`, current, '验收');
    if (iter === 1) {
      addEdge('critic_plan', current, '验收标准');
    } else {
      addEdge(`critic_verify_iter${iter - 1}`, current, '上一轮意见');
    }
  });

  if (idSet.has('guided')) {
    const lastVerify = verifyIters.length > 0 ? verifyIters[verifyIters.length - 1] : 0;
    const lastRefiner = refinerIters.length > 0 ? refinerIters[refinerIters.length - 1] : 0;

    if (lastVerify > 0) {
      addEdge(`critic_verify_iter${lastVerify}`, 'guided', '验收结论');
    } else if (lastRefiner > 0) {
      addEdge(`refiner_iter${lastRefiner}`, 'guided', '修改稿');
    } else {
      addEdge('critic_plan', 'guided', '任务单');
      addEdge('writer', 'guided', '首稿');
    }

    addEdge('planner', 'guided', '大纲');
    addEdge('critic_plan', 'guided', '审稿要点');
  }

  addEdge('guided', 'diagram', '可选');
  addEdge('guided', 'final', '正文');
  addEdge('diagram', 'final', '图示建议');

  return edges;
};

interface StudioPageProps {
  session: Session | null;
  onSignOut: () => Promise<void>;
}

function StudioPage({ session, onSignOut }: StudioPageProps) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [status, setStatus] = useState<AppStatus>('idle');
  const [mode, setMode] = useState<'auto' | 'interactive'>('auto');
  const [nodesById, setNodesById] = useState<Record<string, NodeData>>({});
  const [canvasNodes, setCanvasNodes] = useState<Node<FlowCardData>[]>([]);
  const [nodeOutputs, setNodeOutputs] = useState<
    Record<string, { loading: boolean; content?: string; error?: string }>
  >({});
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [runId, setRunId] = useState<string | null>(null);

  const [leftPanelCollapsed, setLeftPanelCollapsed] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [inspectorMode, setInspectorMode] = useState<'node' | 'waiting'>('node');
  const [logCollapsed, setLogCollapsed] = useState(false);

  const [detailContent, setDetailContent] = useState<NodeDetail | null>(null);
  const [waitingForInput, setWaitingForInput] = useState(false);
  const [pendingInputNodeId, setPendingInputNodeId] = useState<string | null>(null);
  const [editingStep, setEditingStep] = useState(false);
  const [editableStepContent, setEditableStepContent] = useState('');

  const [title, setTitle] = useState('');
  const [topic, setTopic] = useState('');
  const [prompt, setPrompt] = useState('');
  const [sourceFileList, setSourceFileList] = useState<UploadFile[]>([]);
  const [coverFileList, setCoverFileList] = useState<UploadFile[]>([]);
  const [sourceFileHint, setSourceFileHint] = useState('');
  const [coverFileHint, setCoverFileHint] = useState('');
  const [theme, setTheme] = useState('default');
  const [publish, setPublish] = useState(false);
  const [themeOptions, setThemeOptions] = useState<ThemeOption[]>([
    { id: 'default', name: 'Default', description: 'Default theme' },
  ]);
  const [themeLoading, setThemeLoading] = useState(false);
  const [targetWords, setTargetWords] = useState<number | null>(null);
  const [lang, setLang] = useState('zh');
  const [maxIters, setMaxIters] = useState(3);
  const [enableSearch, setEnableSearch] = useState(true);
  const [enableDiagram, setEnableDiagram] = useState(true);
  const [autoTitle, setAutoTitle] = useState(false);
  const initialModelSettings = useMemo(() => readModelSettingsFromStorage(), []);
  const [modelSettingOpen, setModelSettingOpen] = useState(false);
  const [modelConfigs, setModelConfigs] = useState<ModelConfigItem[]>(initialModelSettings.modelConfigs);
  const [defaultModelId, setDefaultModelId] = useState(initialModelSettings.defaultModelId);
  const [agentModels, setAgentModels] = useState<Record<string, string>>(initialModelSettings.agentModels);
  const [selectedPresetKey, setSelectedPresetKey] = useState(MODEL_PRESETS[0]?.key || '');
  const [testingModelMap, setTestingModelMap] = useState<Record<string, boolean>>({});
  const [modelTestResults, setModelTestResults] = useState<Record<string, ModelTestResult>>({});

  const [flowInstance, setFlowInstance] = useState<ReactFlowInstance | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const preferredWsUrlRef = useRef<string | null>(null);
  const wsReconnectTimerRef = useRef<number | null>(null);
  const wsPingTimerRef = useRef<number | null>(null);
  const wsRetryCountRef = useRef(0);
  const wsMessageCountRef = useRef(0);
  const wsOpenAtRef = useRef<number | null>(null);
  const manualCloseSocketsRef = useRef<Set<WebSocket>>(new Set());
  const statusPollTimerRef = useRef<number | null>(null);
  const statusPollFailCountRef = useRef(0);
  const statusRef = useRef<AppStatus>('idle');
  const restoredFromStorageRef = useRef(false);
  const waitingDetailSignatureRef = useRef('');
  const logBodyRef = useRef<HTMLDivElement>(null);
  const runConfigRef = useRef<Partial<ArticleRunUpsertInput>>({});
  const persistedStatusSignatureRef = useRef<Record<string, string>>({});
  const persistedNodeSignatureRef = useRef<Record<string, string>>({});
  const runIdRef = useRef<string | null>(null);

  const getRunNodesCacheKey = useCallback((id: string) => `run_nodes_cache:${id}`, []);

  const configReadonly = Boolean(runId) && status !== 'idle';
  const canStopPipeline = status === 'running' || status === 'waiting';
  const canStartPipeline = status === 'idle';
  const isTerminal = status === 'completed' || status === 'stopped' || status === 'error';

  useEffect(() => {
    setDefaultModelId(prev => ensureDefaultModelId(modelConfigs, prev));
  }, [modelConfigs]);

  useEffect(() => {
    const validIds = new Set(modelConfigs.map(item => item.id));
    setAgentModels(prev => {
      let changed = false;
      const next: Record<string, string> = {};
      Object.entries(prev).forEach(([key, value]) => {
        if (validIds.has(value)) {
          next[key] = value;
        } else {
          changed = true;
        }
      });
      return changed ? next : prev;
    });
  }, [modelConfigs]);

  useEffect(() => {
    persistModelSettingsToStorage(modelConfigs, defaultModelId, agentModels);
  }, [agentModels, defaultModelId, modelConfigs]);

  useEffect(() => {
    statusRef.current = status;
  }, [status]);

  useEffect(() => {
    runIdRef.current = runId;
  }, [runId]);

  useEffect(() => {
    if (!runId) {
      return;
    }
    try {
      localStorage.setItem(getRunNodesCacheKey(runId), JSON.stringify(nodesById));
    } catch {
      // ignore storage quota errors
    }
  }, [getRunNodesCacheKey, nodesById, runId]);

  const addLog = useCallback((msg: string, level: LogEntry['level'] = 'info') => {
    const normalized = sanitizeLogText(msg);
    const entry: LogEntry = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
      message: normalized || msg,
      level,
      timestamp: new Date().toLocaleTimeString(),
    };
    setLogs(prev => [...prev, entry]);
    console.log(`[Log] ${level}: ${normalized || msg}`);
  }, []);

  const fetchOutputForHistory = useCallback(
    async (runIdValue: string, nodeType: string, nodeId?: string): Promise<string | null> => {
      const query = nodeId ? `?node_id=${encodeURIComponent(nodeId)}` : '';
      for (let attempt = 0; attempt < 4; attempt += 1) {
        try {
          const response = await fetch(`/api/pipeline/${runIdValue}/output/${nodeType}${query}`);
          if (response.ok) {
            const data = await response.json();
            return typeof data?.content === 'string' ? data.content : null;
          }
        } catch {
          // retry
        }
        await new Promise(resolve => window.setTimeout(resolve, 500 * (attempt + 1)));
      }
      return null;
    },
    [],
  );

  const persistRunRecord = useCallback(
    async (
      runIdValue: string,
      nextStatus: ArticleRunStatus,
      extras?: {
        result?: { final_path?: string; publish_result?: Record<string, unknown> | null };
        error?: string;
      },
    ) => {
      const userId = session?.user?.id;
      if (!userId || !runIdValue) {
        return;
      }

      const signature = `${nextStatus}:${extras?.result?.final_path || ''}:${extras?.error || ''}`;
      if (persistedStatusSignatureRef.current[runIdValue] === signature) {
        return;
      }
      persistedStatusSignatureRef.current[runIdValue] = signature;

      const baseConfig = runConfigRef.current;
      const payload: ArticleRunUpsertInput = {
        user_id: userId,
        run_id: runIdValue,
        title: baseConfig.title ?? null,
        topic: baseConfig.topic ?? null,
        prompt: baseConfig.prompt ?? null,
        mode: (baseConfig.mode as 'auto' | 'interactive') || mode,
        status: nextStatus,
        publish: Boolean(baseConfig.publish),
        theme: (baseConfig.theme as string) || theme,
        lang: (baseConfig.lang as string) || lang,
        target_words: (baseConfig.target_words as number | null | undefined) ?? targetWords ?? null,
        max_iters: (baseConfig.max_iters as number | null | undefined) ?? maxIters,
        enable_search: (baseConfig.enable_search as boolean | undefined) ?? enableSearch,
        enable_diagram: (baseConfig.enable_diagram as boolean | undefined) ?? enableDiagram,
        auto_title: (baseConfig.auto_title as boolean | undefined) ?? autoTitle,
        source_filename: (baseConfig.source_filename as string | null | undefined) ?? (sourceFileHint || null),
        cover_filename: (baseConfig.cover_filename as string | null | undefined) ?? (coverFileHint || null),
      };

      if (nextStatus === 'completed') {
        const [finalMarkdown, outlineMarkdown] = await Promise.all([
          fetchOutputForHistory(runIdValue, 'final'),
          fetchOutputForHistory(runIdValue, 'outline'),
        ]);
        payload.final_markdown = finalMarkdown;
        payload.outline_markdown = outlineMarkdown;
        payload.final_path = extras?.result?.final_path ?? null;
        payload.publish_result = extras?.result?.publish_result ?? null;
        payload.error_message = null;
      } else if (nextStatus === 'failed') {
        payload.error_message = extras?.error || '运行失败';
      } else if (nextStatus === 'stopped') {
        payload.error_message = '用户手动停止';
      }

      try {
        await upsertArticleRun(payload);
      } catch (error) {
        addLog(`⚠️ 历史记录写入失败: ${error instanceof Error ? error.message : 'unknown'}`, 'warning');
      }
    },
    [
      addLog,
      autoTitle,
      coverFileHint,
      enableDiagram,
      enableSearch,
      fetchOutputForHistory,
      lang,
      maxIters,
      mode,
      session?.user?.id,
      sourceFileHint,
      targetWords,
      theme,
    ],
  );

  const fetchNodeOutputSnapshot = useCallback(
    async (
      runIdValue: string,
      nodeId: string,
    ): Promise<{ nodeType: string; content: string | null; path: string | null } | null> => {
      const nodeType = getOutputTypeForNode(nodeId);
      if (!nodeType) {
        return null;
      }

      const query = `?node_id=${encodeURIComponent(nodeId)}`;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          const response = await fetch(`/api/pipeline/${runIdValue}/output/${nodeType}${query}`);
          if (response.ok) {
            const data = await response.json();
            return {
              nodeType,
              content: typeof data?.content === 'string' ? data.content : null,
              path: typeof data?.path === 'string' ? data.path : null,
            };
          }
        } catch {
          // retry
        }
        await new Promise(resolve => window.setTimeout(resolve, 300 * (attempt + 1)));
      }
      return { nodeType, content: null, path: null };
    },
    [],
  );

  const persistNodeRecord = useCallback(
    async (runIdValue: string, node: NodeData, options?: { forceOutput?: boolean }) => {
      const userId = session?.user?.id;
      if (!userId || !runIdValue || !node?.node_id) {
        return;
      }

      const normalizedStatus = normalizeStatus(node.status);
      const nodeKey = `${runIdValue}:${node.node_id}`;
      const signature = `${normalizedStatus}|${node.message || ''}|${node.iteration ?? ''}`;
      if (!options?.forceOutput && persistedNodeSignatureRef.current[nodeKey] === signature) {
        return;
      }

      const shouldFetchOutput =
        options?.forceOutput || normalizedStatus === 'completed' || normalizedStatus === 'waiting' || normalizedStatus === 'skipped';
      const outputSnapshot = shouldFetchOutput ? await fetchNodeOutputSnapshot(runIdValue, node.node_id) : null;

      const cachedOutput = nodeOutputs[node.node_id]?.content;
      const resolvedMarkdown =
        outputSnapshot && outputSnapshot.content !== null
          ? outputSnapshot.content
          : typeof cachedOutput === 'string'
            ? cachedOutput
            : undefined;

      const resolvedPath = outputSnapshot && outputSnapshot.path !== null ? outputSnapshot.path : undefined;

      const payload: ArticleRunNodeUpsertInput = {
        user_id: userId,
        run_id: runIdValue,
        node_id: node.node_id,
        node_name: node.node_name || null,
        output_type: outputSnapshot?.nodeType ?? getOutputTypeForNode(node.node_id),
        iteration: node.iteration ?? extractIteration(node.node_id) ?? null,
        status: normalizedStatus,
        message: node.message || null,
        ...(resolvedMarkdown !== undefined ? { output_markdown: resolvedMarkdown } : {}),
        ...(resolvedPath !== undefined ? { output_path: resolvedPath } : {}),
      };

      try {
        await upsertArticleRunNode(payload);
        persistedNodeSignatureRef.current[nodeKey] = signature;
      } catch (error) {
        addLog(`⚠️ 节点记录写入失败: ${error instanceof Error ? error.message : 'unknown'}`, 'warning');
      }
    },
    [addLog, fetchNodeOutputSnapshot, nodeOutputs, session?.user?.id],
  );

  useEffect(() => {
    let cancelled = false;
    const fetchThemes = async () => {
      setThemeLoading(true);
      try {
        const response = await fetch('/api/publisher/themes');
        const data = await response.json();
        const themes: ThemeOption[] = Array.isArray(data?.themes)
          ? data.themes
              .filter((item: any) => item?.id)
              .map((item: any) => ({
                id: String(item.id),
                name: String(item.name || item.id),
                description: String(item.description || ''),
              }))
          : [];
        if (!cancelled && themes.length > 0) {
          setThemeOptions(themes);
          setTheme(prev => (themes.some(t => t.id === prev) ? prev : themes[0].id));
          if (data?.warning) {
            addLog(`⚠️ 主题列表回退: ${String(data.warning)}`, 'warning');
          }
        }
      } catch (error) {
        if (!cancelled) {
          addLog(`⚠️ 主题列表加载失败: ${error instanceof Error ? error.message : 'unknown'}`, 'warning');
        }
      } finally {
        if (!cancelled) {
          setThemeLoading(false);
        }
      }
    };

    void fetchThemes();
    return () => {
      cancelled = true;
    };
  }, [addLog]);

  const modelConfigOptions = useMemo(
    () =>
      modelConfigs.map(item => ({
        value: item.id,
        label: `${item.name || item.id} · ${item.model || '未设置模型'}`,
      })),
    [modelConfigs],
  );

  const upsertModelConfig = useCallback((configId: string, patch: Partial<ModelConfigItem>) => {
    setModelConfigs(prev => prev.map(item => (item.id === configId ? { ...item, ...patch } : item)));
  }, []);

  const addModelConfig = useCallback(() => {
    const next = createEmptyModelConfig();
    setModelConfigs(prev => [...prev, next]);
    setDefaultModelId(prev => (prev ? prev : next.id));
  }, []);

  const addPresetModelConfig = useCallback(() => {
    const preset = MODEL_PRESETS.find(item => item.key === selectedPresetKey) || MODEL_PRESETS[0];
    if (!preset) {
      return;
    }
    const next = createModelConfigFromPreset(preset);
    setModelConfigs(prev => [...prev, next]);
    setDefaultModelId(prev => (prev ? prev : next.id));
    message.success(`已添加预置模型：${preset.label}`);
  }, [selectedPresetKey]);

  const removeModelConfig = useCallback((configId: string) => {
    setModelConfigs(prev => {
      const next = prev.filter(item => item.id !== configId);
      setDefaultModelId(current => ensureDefaultModelId(next, current === configId ? '' : current));
      setAgentModels(current => {
        const normalized: Record<string, string> = {};
        Object.entries(current).forEach(([key, value]) => {
          if (value !== configId) {
            normalized[key] = value;
          }
        });
        return normalized;
      });
      return next;
    });
  }, []);

  const testModelConfig = useCallback(
    async (configId: string) => {
      const config = modelConfigs.find(item => item.id === configId);
      if (!config) {
        return;
      }
      if (!config.model.trim()) {
        message.warning('请先填写 Model 后再测试。');
        return;
      }

      setTestingModelMap(prev => ({ ...prev, [configId]: true }));
      try {
        const response = await fetch('/api/models/test', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            id: config.id,
            name: config.name,
            provider: config.provider,
            base_url: config.base_url,
            api_key: config.api_key,
            model: config.model,
          }),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data?.ok) {
          throw new Error(data?.message || data?.detail || '模型测试失败');
        }
        const successMessage = String(data?.message || '模型连接测试成功');
        setModelTestResults(prev => ({
          ...prev,
          [configId]: {
            ok: true,
            message: successMessage,
            checked_at: Date.now(),
          },
        }));
        message.success(`${config.name || config.id} 测试成功`);
      } catch (error) {
        const failMessage = error instanceof Error ? error.message : '模型测试失败';
        setModelTestResults(prev => ({
          ...prev,
          [configId]: {
            ok: false,
            message: failMessage,
            checked_at: Date.now(),
          },
        }));
        message.error(failMessage);
      } finally {
        setTestingModelMap(prev => {
          const next = { ...prev };
          delete next[configId];
          return next;
        });
      }
    },
    [modelConfigs],
  );

  const buildModelRuntimePayload = useCallback(() => {
    const normalized = normalizeModelConfigsInput(
      modelConfigs.map(item => ({
        id: item.id,
        name: item.name.trim(),
        provider: item.provider.trim(),
        base_url: item.base_url.trim(),
        api_key: item.api_key.trim(),
        model: item.model.trim(),
      })),
    );
    const defaultId = ensureDefaultModelId(normalized, defaultModelId);
    const validIds = new Set(normalized.map(item => item.id));
    const normalizedAgentMap: Record<string, string> = {};
    Object.entries(agentModels).forEach(([key, value]) => {
      const roleKey = key.trim().toLowerCase();
      const configId = String(value || '').trim();
      if (!roleKey || !configId || !validIds.has(configId) || configId === defaultId) {
        return;
      }
      normalizedAgentMap[roleKey] = configId;
    });
    return {
      model_configs: normalized,
      default_model_id: defaultId || null,
      agent_models: normalizedAgentMap,
    };
  }, [agentModels, defaultModelId, modelConfigs]);

  const upsertNode = useCallback((node: NodeData) => {
    setNodesById(prev => {
      const next = { ...prev };
      let changed = false;
      const incomingRank = getNodeExecutionRank(node.node_id);

      Object.entries(next).forEach(([existingId, existingNode]) => {
        if (existingId === node.node_id) {
          return;
        }
        if (existingNode.status !== 'running') {
          return;
        }

        const existingRank = getNodeExecutionRank(existingId);
        const shouldComplete = existingRank < incomingRank;

        if (!shouldComplete) {
          return;
        }

        next[existingId] = {
          ...existingNode,
          status: 'completed',
          message: existingNode.message?.includes('完成') ? existingNode.message : '执行完成',
        };
        changed = true;
      });

      const current = next[node.node_id];
      const nextStatus = normalizeStatus(node.status || current?.status);
      const nextMessage =
        node.message ||
        current?.message ||
        (nextStatus === 'completed' ? '执行完成' : '等待执行...');
      const mergedNode: NodeData = {
        ...current,
        ...node,
        status: nextStatus,
        message: nextMessage,
      };
      const isSameNode =
        current &&
        current.node_name === mergedNode.node_name &&
        current.order === mergedNode.order &&
        current.status === mergedNode.status &&
        current.message === mergedNode.message &&
        current.iteration === mergedNode.iteration &&
        current.timestamp === mergedNode.timestamp;

      if (!changed && isSameNode) {
        return prev;
      }

      if (!current || current.status !== nextStatus || current.message !== nextMessage) {
        console.log(
          `[App][Node] upsert ${JSON.stringify({
            node_id: node.node_id,
            prev_status: current?.status,
            next_status: nextStatus,
            message: nextMessage,
          })}`,
        );
      }
      return {
        ...next,
        [node.node_id]: mergedNode,
      };
    });
  }, []);

  useEffect(() => {
    if (!session?.user?.id || !runId) {
      return;
    }
    Object.values(nodesById).forEach(node => {
      void persistNodeRecord(runId, node);
    });
  }, [nodesById, persistNodeRecord, runId, session?.user?.id]);

  useEffect(() => {
    if (!session?.user?.id || !runId) {
      return;
    }
    if (status !== 'completed' && status !== 'stopped') {
      return;
    }
    Object.values(nodesById).forEach(node => {
      void persistNodeRecord(runId, node, { forceOutput: true });
    });
  }, [nodesById, persistNodeRecord, runId, session?.user?.id, status]);

  const completeAllRunningNodes = useCallback(() => {
    setNodesById(prev => {
      const next = { ...prev };
      Object.entries(next).forEach(([nodeId, node]) => {
        if (node.status !== 'running') {
          return;
        }
        next[nodeId] = {
          ...node,
          status: 'completed',
          message: node.message?.includes('完成') ? node.message : '执行完成',
        };
      });
      return next;
    });
  }, []);

  const clearWsHeartbeat = useCallback(() => {
    if (wsPingTimerRef.current) {
      window.clearInterval(wsPingTimerRef.current);
      wsPingTimerRef.current = null;
    }
  }, []);

  const clearReconnectTimer = useCallback(() => {
    if (wsReconnectTimerRef.current) {
      window.clearTimeout(wsReconnectTimerRef.current);
      wsReconnectTimerRef.current = null;
    }
  }, []);

  const clearStatusPolling = useCallback(() => {
    if (statusPollTimerRef.current) {
      window.clearInterval(statusPollTimerRef.current);
      statusPollTimerRef.current = null;
    }
  }, []);

  const closeActiveWebSocket = useCallback(() => {
    clearWsHeartbeat();
    if (wsRef.current) {
      manualCloseSocketsRef.current.add(wsRef.current);
      wsRef.current.close();
      wsRef.current = null;
    }
    wsOpenAtRef.current = null;
  }, [clearWsHeartbeat]);

  const syncFromStatus = useCallback((statusData: any, runIdValue?: string, quiet = false) => {
    if (!statusData || typeof statusData !== 'object') {
      return;
    }
    const currentRunId = runIdValue || runId;

    if (!quiet) {
      console.log(
        `[App][Poll] status snapshot ${JSON.stringify({
          status: statusData.status,
          nodes_count: statusData.nodes_count ?? (Array.isArray(statusData.nodes) ? statusData.nodes.length : 0),
          server_pid: statusData.server_pid,
          sample_node_ids: Array.isArray(statusData.nodes)
            ? statusData.nodes.slice(-5).map((n: NodeData) => n.node_id)
            : [],
        })}`,
      );
    }

    if (Array.isArray(statusData.nodes)) {
      const latestNodeById = new Map<string, NodeData>();
      statusData.nodes.forEach((node: NodeData) => {
        if (node?.node_id) {
          latestNodeById.set(node.node_id, node);
        }
      });
      latestNodeById.forEach(node => upsertNode(node));
    }

    const currentStatus = statusData.status;
    if (currentStatus === 'running') {
      setStatus('running');
      if (currentRunId) {
        void persistRunRecord(currentRunId, 'running');
      }
    } else if (currentStatus === 'waiting_for_input') {
      setStatus('waiting');
      setWaitingForInput(true);
      const pendingId = statusData.node_id || inferNodeIdFromStepName(statusData.step_name) || 'current';
      const waitingTitle = statusData.step_name || '等待确认';
      const waitingOutput = statusData.step_output || '';
      setPendingInputNodeId(pendingId);
      setInspectorMode('waiting');
      setInspectorOpen(true);
      if (pendingId !== 'current') {
        setSelectedNodeId(pendingId);
      }
      const waitingSig = `${pendingId}::${waitingTitle}::${waitingOutput}`;
      if (waitingDetailSignatureRef.current !== waitingSig) {
        waitingDetailSignatureRef.current = waitingSig;
        setEditableStepContent(waitingOutput);
        setDetailContent({
          title: waitingTitle,
          content: waitingOutput,
          nodeId: pendingId,
        });
      }
      if (currentRunId) {
        void persistRunRecord(currentRunId, 'waiting_for_input');
      }
    } else if (currentStatus === 'completed') {
      completeAllRunningNodes();
      setStatus('completed');
      setWaitingForInput(false);
      setPendingInputNodeId(null);
      waitingDetailSignatureRef.current = '';
      upsertNode({
        node_id: FINAL_NODE_ID,
        node_name: '最终输出',
        order: 8,
        status: 'completed',
        message: '文章生成完成',
        timestamp: new Date().toISOString(),
      });
      localStorage.removeItem('currentRunId');
      if (currentRunId) {
        void persistRunRecord(currentRunId, 'completed', {
          result: statusData?.result,
        });
      }
      if (!quiet) {
        addLog('✅ 轮询检测到任务完成', 'success');
      }
    } else if (currentStatus === 'stopped') {
      completeAllRunningNodes();
      setStatus('stopped');
      setWaitingForInput(false);
      setPendingInputNodeId(null);
      waitingDetailSignatureRef.current = '';
      if (currentRunId) {
        localStorage.setItem('currentRunId', currentRunId);
      }
      if (currentRunId) {
        void persistRunRecord(currentRunId, 'stopped');
      }
      if (!quiet) {
        addLog('⚠️ 轮询检测到任务已停止', 'warning');
      }
    } else if (currentStatus === 'failed') {
      setStatus('error');
      setWaitingForInput(false);
      setPendingInputNodeId(null);
      waitingDetailSignatureRef.current = '';
      localStorage.removeItem('currentRunId');
      if (currentRunId) {
        void persistRunRecord(currentRunId, 'failed', { error: statusData.error || '未知错误' });
      }
      if (!quiet) {
        addLog(`❌ 轮询检测到任务失败: ${statusData.error || '未知错误'}`, 'error');
      }
    }
  }, [addLog, completeAllRunningNodes, persistRunRecord, upsertNode]);

  const startStatusPolling = useCallback((id: string) => {
    clearStatusPolling();
    statusPollFailCountRef.current = 0;
    const pollOnce = async (quiet = false) => {
      try {
        const response = await fetch(`/api/pipeline/${id}/status`);
        if (!response.ok) {
          statusPollFailCountRef.current += 1;
          if (!quiet && (statusPollFailCountRef.current <= 2 || statusPollFailCountRef.current % 5 === 0)) {
            addLog(`⚠️ 状态轮询失败: HTTP ${response.status}`, 'warning');
          }
          return;
        }
        const statusData = await response.json();
        statusPollFailCountRef.current = 0;
        syncFromStatus(statusData, id, quiet);
      } catch (error) {
        statusPollFailCountRef.current += 1;
        if (!quiet && (statusPollFailCountRef.current <= 2 || statusPollFailCountRef.current % 5 === 0)) {
          addLog(`⚠️ 状态轮询异常: ${error instanceof Error ? error.message : 'unknown'}`, 'warning');
        }
      }
    };

    void pollOnce(true);
    statusPollTimerRef.current = window.setInterval(() => {
      void pollOnce(false);
    }, 2500);
  }, [addLog, clearStatusPolling, syncFromStatus]);

  const getWsCandidates = useCallback((id: string): string[] => {
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const hostname = window.location.hostname;
    const host = window.location.host;
    const envWsBase = (import.meta as { env?: Record<string, string | undefined> }).env?.VITE_WS_BASE?.trim();

    const candidates: string[] = [];

    if (preferredWsUrlRef.current) {
      try {
        const preferred = new URL(preferredWsUrlRef.current);
        preferred.pathname = `/ws/${id}`;
        preferred.search = '';
        preferred.hash = '';
        if (preferred.port === '8000' || preferred.hostname === '127.0.0.1') {
          candidates.push(preferred.toString());
        }
      } catch {
        // ignore malformed cache
      }
    }

    if (envWsBase) {
      const normalized = envWsBase.replace(/\/+$/, '');
      candidates.push(`${normalized}/ws/${id}`);
    }

    candidates.push(
      `${protocol}://127.0.0.1:8000/ws/${id}`,
      `${protocol}://localhost:8000/ws/${id}`,
      `${protocol}://${hostname}:8000/ws/${id}`,
      `${protocol}://${host}/ws/${id}`,
    );

    const seen = new Set<string>();
    return candidates.filter(url => {
      if (seen.has(url)) {
        return false;
      }
      seen.add(url);
      return true;
    });
  }, []);

  const scheduleReconnect = useCallback((id: string, reason: string) => {
    if (statusRef.current !== 'running' && statusRef.current !== 'waiting') {
      return;
    }

    const nextAttempt = wsRetryCountRef.current + 1;
    if (nextAttempt > 6) {
      addLog(`❌ WebSocket 重连失败，已达到上限（原因: ${reason}）`, 'error');
      return;
    }

    wsRetryCountRef.current = nextAttempt;
    const delay = Math.min(1000 * 2 ** (nextAttempt - 1), 10000);
    addLog(`⚠️ WebSocket 断开，${Math.ceil(delay / 1000)} 秒后重连（第 ${nextAttempt} 次）`, 'warning');

    clearReconnectTimer();
    wsReconnectTimerRef.current = window.setTimeout(() => {
      connectWebSocket(id, true);
    }, delay);
  }, [addLog, clearReconnectTimer]);

  const handleWsMessage = useCallback((data: any) => {
    wsMessageCountRef.current += 1;
    const messageType = data?.type || 'unknown';
    if (messageType !== 'pong') {
      console.log('[App][WS] message:', {
        index: wsMessageCountRef.current,
        type: messageType,
        run_id: data?.run_id,
      });
    }

    switch (data.type) {
      case 'init':
        console.log('[App][WS] init payload:', {
          status: data.status,
          nodes: Array.isArray(data.nodes) ? data.nodes.length : 0,
        });
        if (data.status === 'running') {
          setStatus('running');
        }
        if (data.status === 'waiting_for_input') {
          setStatus('waiting');
          setWaitingForInput(true);
        }
        if (Array.isArray(data.nodes)) {
          const latestNodeById = new Map<string, NodeData>();
          data.nodes.forEach((node: NodeData) => {
            if (node?.node_id) {
              latestNodeById.set(node.node_id, node);
            }
          });
          latestNodeById.forEach(node => upsertNode(node));
        }
        break;

      case 'node_update':
        if (data.node) {
          console.log('[App][WS] node_update:', {
            node_id: data.node.node_id,
            status: data.node.status,
            message: data.node.message,
          });
          upsertNode(data.node as NodeData);
        }
        break;

      case 'log':
        addLog(data.message, data.level || 'info');
        break;

      case 'pong':
        if (wsMessageCountRef.current % 6 === 0) {
          console.log('[App][WS] pong heartbeat ok');
        }
        break;

      case 'diagnostic':
        addLog(
          `🧪 WS诊断: pid=${data.server_pid ?? '-'} has_run=${String(data.status_found)} connections=${data.active_connections ?? '-'}`,
          'info',
        );
        break;

      case 'status_update':
        const effectiveRunId = data?.run_id || runIdRef.current;
        if (data.status === 'running') {
          setStatus('running');
          setWaitingForInput(false);
          setPendingInputNodeId(null);
          waitingDetailSignatureRef.current = '';
          if (effectiveRunId) {
            void persistRunRecord(effectiveRunId, 'running');
          }
          break;
        }
        if (data.status === 'completed') {
          completeAllRunningNodes();
          setStatus('completed');
          setWaitingForInput(false);
          setPendingInputNodeId(null);
          waitingDetailSignatureRef.current = '';
          upsertNode({
            node_id: FINAL_NODE_ID,
            node_name: '最终输出',
            order: 8,
            status: 'completed',
            message: '文章生成完成',
            timestamp: new Date().toISOString(),
          });
          addLog('✅ 文章生成完成', 'success');
          localStorage.removeItem('currentRunId');
          if (effectiveRunId) {
            void persistRunRecord(effectiveRunId, 'completed', {
              result: data.result,
            });
          }
          break;
        }
        if (data.status === 'stopped') {
          completeAllRunningNodes();
          setStatus('stopped');
          setWaitingForInput(false);
          setPendingInputNodeId(null);
          waitingDetailSignatureRef.current = '';
          addLog('⚠️ 生成已停止', 'warning');
          if (effectiveRunId) {
            localStorage.setItem('currentRunId', effectiveRunId);
          }
          if (effectiveRunId) {
            void persistRunRecord(effectiveRunId, 'stopped');
          }
          break;
        }
        if (data.status === 'failed' || data.status === 'error') {
          setStatus('error');
          setWaitingForInput(false);
          setPendingInputNodeId(null);
          waitingDetailSignatureRef.current = '';
          addLog(`❌ ${data.error || data.message || '生成失败'}`, 'error');
          localStorage.removeItem('currentRunId');
          if (effectiveRunId) {
            void persistRunRecord(effectiveRunId, 'failed', {
              error: data.error || data.message || '生成失败',
            });
          }
        }
        break;

      case 'waiting_for_input': {
        const mappedNodeId = data.node_id || inferNodeIdFromStepName(data.step_name) || 'current';
        if (mappedNodeId !== 'current') {
          upsertNode({
            node_id: mappedNodeId,
            node_name: data.step_name || mappedNodeId,
            order: getNodeStage(mappedNodeId),
            status: 'completed',
            message: '等待人工确认',
            timestamp: new Date().toISOString(),
          });
        }

        setStatus('waiting');
        setWaitingForInput(true);
        setPendingInputNodeId(mappedNodeId);
        setInspectorMode('waiting');
        setInspectorOpen(true);
        if (mappedNodeId !== 'current') {
          setSelectedNodeId(mappedNodeId);
        }
        const waitingTitle = data.step_name || '等待确认';
        const waitingOutput = data.step_output || '';
        const waitingSig = `${mappedNodeId}::${waitingTitle}::${waitingOutput}`;
        if (waitingDetailSignatureRef.current !== waitingSig) {
          waitingDetailSignatureRef.current = waitingSig;
          setEditingStep(false);
          setEditableStepContent(waitingOutput);
          setDetailContent({
            title: waitingTitle,
            content: waitingOutput,
            nodeId: mappedNodeId,
          });
          addLog(`⏳ 等待确认: ${data.step_name}`, 'warning');
        }
        if (effectiveRunId) {
          void persistRunRecord(effectiveRunId, 'waiting_for_input');
        }
        break;
      }

      case 'error':
        setStatus('error');
        setWaitingForInput(false);
        setPendingInputNodeId(null);
        addLog(`❌ ${data.message || 'WebSocket 错误'}`, 'error');
        break;

      default:
        console.log('[App] Unknown WebSocket message:', data);
        addLog(`ℹ️ 收到未识别的 WS 消息类型: ${String(messageType)}`, 'info');
    }
  }, [addLog, completeAllRunningNodes, persistRunRecord, runId, upsertNode]);

  const connectWebSocket = useCallback((id: string, isReconnect = false) => {
    clearReconnectTimer();
    closeActiveWebSocket();

    const candidates = getWsCandidates(id);
    console.log('[App][WS] candidate urls:', candidates);
    let candidateIndex = 0;

    const tryConnect = () => {
      if (candidateIndex >= candidates.length) {
        scheduleReconnect(id, 'all_candidates_failed');
        return;
      }

      const wsUrl = candidates[candidateIndex];
      candidateIndex += 1;

      console.log('[App] Connecting WebSocket:', wsUrl);
      addLog(`正在连接 WebSocket: ${wsUrl}`, 'info');

      const ws = new WebSocket(wsUrl);
      let opened = false;
      let movedToNext = false;
      const moveToNextCandidate = () => {
        if (movedToNext) {
          return;
        }
        movedToNext = true;
        tryConnect();
      };
      const connectTimeout = window.setTimeout(() => {
        if (opened) {
          return;
        }
        addLog(`⚠️ WebSocket 连接超时: ${wsUrl}`, 'warning');
        try {
          ws.close();
        } catch {
          // ignore
        }
        moveToNextCandidate();
      }, 3500);

      ws.onopen = () => {
        window.clearTimeout(connectTimeout);
        opened = true;
        wsRef.current = ws;
        wsOpenAtRef.current = Date.now();
        if (wsUrl.includes(':8000') || wsUrl.includes('127.0.0.1')) {
          preferredWsUrlRef.current = wsUrl;
        }
        wsRetryCountRef.current = 0;

        clearWsHeartbeat();
        wsPingTimerRef.current = window.setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'ping', ts: Date.now() }));
          }
        }, 15000);

        void fetch(`/api/pipeline/${id}/status`)
          .then(async res => {
            if (!res.ok) {
              console.warn('[App][WS] status probe failed:', res.status, wsUrl);
              return;
            }
            const snapshot = await res.json();
            console.log('[App][WS] status probe:', {
              wsUrl,
              status: snapshot?.status,
              nodes_count: snapshot?.nodes_count,
              server_pid: snapshot?.server_pid,
            });
          })
          .catch(err => {
            console.warn('[App][WS] status probe error:', err);
          });

        if (isReconnect) {
          addLog(`✅ WebSocket 重连成功: ${wsUrl}`, 'success');
        } else {
          addLog(`✅ WebSocket 连接成功: ${wsUrl}`, 'success');
        }
      };

      ws.onmessage = event => {
        try {
          const data = JSON.parse(event.data);
          handleWsMessage(data);
        } catch (error) {
          console.error('[App] WS message parse error:', error);
        }
      };

      ws.onerror = error => {
        console.error('[App] WebSocket error:', error);
        if (!opened) {
          window.clearTimeout(connectTimeout);
          addLog(`⚠️ WebSocket 握手失败，尝试下一个地址: ${wsUrl}`, 'warning');
          moveToNextCandidate();
          try {
            ws.close();
          } catch {
            // ignore
          }
          return;
        }
        addLog('❌ WebSocket 连接错误', 'error');
      };

      ws.onclose = event => {
        window.clearTimeout(connectTimeout);
        clearWsHeartbeat();
        const openedAt = wsOpenAtRef.current;
        const wasManualClose = manualCloseSocketsRef.current.has(ws);
        if (wasManualClose) {
          manualCloseSocketsRef.current.delete(ws);
        }
        if (wsRef.current === ws) {
          wsRef.current = null;
        }

        if (!opened) {
          wsOpenAtRef.current = null;
          addLog(`⚠️ WebSocket 未建立即关闭(code=${event.code}) ${wsUrl}`, 'warning');
          moveToNextCandidate();
          return;
        }

        const livedMs = openedAt ? Date.now() - openedAt : null;
        console.log('[App] WebSocket closed:', event.code, event.reason, wsUrl);
        wsOpenAtRef.current = null;
        if (wasManualClose) {
          addLog(`ℹ️ WebSocket 主动关闭(code=${event.code}) ${wsUrl}`, 'info');
          return;
        }

        addLog(`⚠️ WebSocket 已关闭(code=${event.code}) ${wsUrl}${livedMs ? `，持续 ${livedMs}ms` : ''}`, 'warning');
        if (statusRef.current === 'running' || statusRef.current === 'waiting') {
          scheduleReconnect(id, `close_${event.code}`);
        }
      };
    };

    tryConnect();
  }, [addLog, clearReconnectTimer, clearWsHeartbeat, closeActiveWebSocket, getWsCandidates, handleWsMessage, scheduleReconnect]);

  useEffect(() => {
    return () => {
      clearReconnectTimer();
      clearStatusPolling();
      closeActiveWebSocket();
    };
  }, [clearReconnectTimer, clearStatusPolling, closeActiveWebSocket]);

  const startPipeline = async () => {
    const sourceUpload = sourceFileList[0]?.originFileObj;
    const coverUpload = coverFileList[0]?.originFileObj;
    if (!prompt.trim() && !sourceUpload) {
      message.warning('请填写 Prompt 或上传 Source 文件');
      return;
    }

    console.log('[App] Starting pipeline');
    clearReconnectTimer();
    clearStatusPolling();
    closeActiveWebSocket();
    wsRetryCountRef.current = 0;
    setLogs([]);
    setNodesById({});
    setCanvasNodes([]);
    setNodeOutputs({});
    setSelectedNodeId(null);
    setInspectorMode('node');
    setInspectorOpen(false);
    setWaitingForInput(false);
    setPendingInputNodeId(null);
    waitingDetailSignatureRef.current = '';
    setDetailContent(null);
    setEditingStep(false);
    setEditableStepContent('');
    setLogCollapsed(false);
    persistedStatusSignatureRef.current = {};
    persistedNodeSignatureRef.current = {};

    setStatus('running');
    addLog('🚀 开始生成文章...', 'running');
    setSourceFileHint(sourceUpload?.name || '');
    setCoverFileHint(coverUpload?.name || '');
    const promptFirstLine = prompt
      .split('\n')
      .map(line => line.trim())
      .find(Boolean);
    const fallbackName = (title.trim() || topic.trim() || promptFirstLine || '').slice(0, 60);
    const modelRuntimePayload = buildModelRuntimePayload();
    const hasModelConfigInput = modelConfigs.some(
      item =>
        item.name.trim() ||
        item.provider.trim() ||
        item.base_url.trim() ||
        item.api_key.trim() ||
        item.model.trim(),
    );
    if (hasModelConfigInput && modelRuntimePayload.model_configs.length === 0) {
      addLog('⚠️ 模型配置未填写完整（至少需要 model），已回退为环境变量默认模型。', 'warning');
    }

    const runConfig: Partial<ArticleRunUpsertInput> = {
      title: fallbackName || null,
      topic: topic.trim() || null,
      prompt: prompt.trim() || null,
      mode,
      publish,
      theme: theme || 'default',
      lang,
      target_words: targetWords ?? null,
      max_iters: maxIters,
      enable_search: enableSearch,
      enable_diagram: enableDiagram,
      auto_title: autoTitle,
      source_filename: sourceUpload?.name || null,
      cover_filename: coverUpload?.name || null,
    };
    runConfigRef.current = {
      ...runConfig,
      ...(modelRuntimePayload.model_configs.length > 0
        ? ({
            model_configs: modelRuntimePayload.model_configs.map(item => ({
              ...item,
              api_key: item.api_key ? '***' : '',
            })),
            default_model_id: modelRuntimePayload.default_model_id,
            agent_models: modelRuntimePayload.agent_models,
          } as Record<string, unknown>)
        : {}),
    } as Partial<ArticleRunUpsertInput>;

    const formData = new FormData();
    if (title.trim()) {
      formData.append('title', title.trim());
    }
    if (topic.trim()) {
      formData.append('topic', topic.trim());
    }
    if (prompt.trim()) {
      formData.append('prompt', prompt.trim());
    }
    if (sourceUpload) {
      formData.append('source_file', sourceUpload);
    }
    if (coverUpload) {
      formData.append('cover_file', coverUpload);
    }
    formData.append('theme', theme || 'default');
    formData.append('publish', String(publish));
    formData.append('lang', lang);
    if (typeof targetWords === 'number') {
      formData.append('target_words', String(targetWords));
    }
    formData.append('max_iters', String(maxIters));
    formData.append('enable_search', String(enableSearch));
    formData.append('enable_diagram', String(enableDiagram));
    formData.append('auto_title', String(autoTitle));
    formData.append('interactive', String(mode === 'interactive'));
    if (modelRuntimePayload.model_configs.length > 0) {
      formData.append('model_configs', JSON.stringify(modelRuntimePayload.model_configs));
      if (modelRuntimePayload.default_model_id) {
        formData.append('default_model_id', modelRuntimePayload.default_model_id);
      }
      if (Object.keys(modelRuntimePayload.agent_models).length > 0) {
        formData.append('agent_models', JSON.stringify(modelRuntimePayload.agent_models));
      }
    }

    try {
      const response = await fetch('/api/pipeline/start', {
        method: 'POST',
        body: formData,
      });

      const result = await response.json();
      console.log('[App] Start response:', result);

      if (!response.ok) {
        throw new Error(result?.detail || result?.message || '启动失败');
      }

      if (!result.run_id) {
        throw new Error(result?.message || '未返回 run_id');
      }

      setRunId(result.run_id);
      runIdRef.current = result.run_id;
      localStorage.setItem('currentRunId', result.run_id);
      void persistRunRecord(result.run_id, 'running');
      startStatusPolling(result.run_id);
      connectWebSocket(result.run_id);
    } catch (error) {
      console.error('[App] Start error:', error);
      setStatus('error');
      addLog(`❌ ${error instanceof Error ? error.message : '启动失败'}`, 'error');
    }
  };

  const stopPipeline = async () => {
    if (!runId) {
      return;
    }

    try {
      await fetch(`/api/pipeline/${runId}/stop`, { method: 'POST' });
      clearReconnectTimer();
      clearStatusPolling();
      closeActiveWebSocket();
      setStatus('stopped');
      setWaitingForInput(false);
      setPendingInputNodeId(null);
      waitingDetailSignatureRef.current = '';
      addLog('⚠️ 用户停止了生成', 'warning');
      localStorage.setItem('currentRunId', runId);
      void persistRunRecord(runId, 'stopped');
    } catch (error) {
      console.error('[App] Stop error:', error);
      addLog('❌ 停止失败', 'error');
    }
  };

  const resumePipeline = async () => {
    if (!runId) {
      return;
    }

    try {
      clearReconnectTimer();
      clearStatusPolling();
      closeActiveWebSocket();
      wsRetryCountRef.current = 0;

      const response = await fetch(`/api/pipeline/${runId}/resume`, { method: 'POST' });
      const result = await response.json();
      if (!response.ok) {
        throw new Error(result?.detail || result?.message || '恢复执行失败');
      }

      setStatus('running');
      setWaitingForInput(false);
      setPendingInputNodeId(null);
      waitingDetailSignatureRef.current = '';
      setEditingStep(false);
      addLog('♻️ 正在从中断点恢复执行...', 'info');
      localStorage.setItem('currentRunId', runId);
      void persistRunRecord(runId, 'running');
      startStatusPolling(runId);
      connectWebSocket(runId, true);
    } catch (error) {
      console.error('[App] Resume error:', error);
      addLog(`❌ ${error instanceof Error ? error.message : '恢复执行失败'}`, 'error');
    }
  };

  const continuePipeline = async (editedContent?: string) => {
    if (!runId) {
      return;
    }

    try {
      const response = await fetch(`/api/pipeline/${runId}/continue`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ edited_content: editedContent }),
      });

      if (!response.ok) {
        const err = await response.json();
        throw new Error(err?.detail || '继续执行失败');
      }

      setWaitingForInput(false);
      setPendingInputNodeId(null);
      waitingDetailSignatureRef.current = '';
      setEditingStep(false);
      setInspectorMode('node');
      setInspectorOpen(false);
      setStatus('running');
      addLog('▶️ 已继续执行工作流', 'running');
      void persistRunRecord(runId, 'running');
    } catch (error) {
      console.error('[App] Continue error:', error);
      addLog(`❌ ${error instanceof Error ? error.message : '继续执行失败'}`, 'error');
    }
  };

  const fetchNodeOutput = useCallback(async (nodeId: string) => {
    if (!runId) {
      return;
    }

    const nodeType = getOutputTypeForNode(nodeId);
    if (!nodeType) {
      return;
    }

    setNodeOutputs(prev => ({
      ...prev,
      [nodeId]: {
        loading: true,
        error: undefined,
        content: prev[nodeId]?.content,
      },
    }));

    let httpStatus: number | null = null;

    try {
      const response = await fetch(`/api/pipeline/${runId}/output/${nodeType}?node_id=${encodeURIComponent(nodeId)}`);
      httpStatus = response.status;
      if (!response.ok) {
        throw new Error('节点输出文件暂未生成');
      }

      const data = await response.json();
      const markdown = typeof data?.content === 'string' ? data.content : '';

      setNodeOutputs(prev => ({
        ...prev,
        [nodeId]: {
          loading: false,
          error: undefined,
          content: markdown,
        },
      }));

      if (session?.user?.id) {
        const node = nodesById[nodeId];
        if (node) {
          void upsertArticleRunNode({
            user_id: session.user.id,
            run_id: runId,
            node_id: nodeId,
            node_name: node.node_name || null,
            output_type: getOutputTypeForNode(nodeId),
            iteration: node.iteration ?? extractIteration(nodeId) ?? null,
            status: normalizeStatus(node.status),
            message: node.message || null,
            output_markdown: markdown,
            output_path: typeof data?.path === 'string' ? data.path : null,
          }).catch(() => {
            // ignore persistence errors during lazy hydration
          });
        }
      }
    } catch (error) {
      console.error('[App] Fetch node detail error:', error);
      setNodeOutputs(prev => ({
        ...prev,
        [nodeId]: {
          loading: false,
          error:
            prev[nodeId]?.content && prev[nodeId]?.content.trim()
              ? undefined
              : httpStatus === 404 && (statusRef.current === 'completed' || statusRef.current === 'stopped')
                ? '该历史节点未持久化输出内容'
                : error instanceof Error
                  ? error.message
                  : '节点输出加载失败',
          content: prev[nodeId]?.content,
        },
      }));
    }
  }, [nodesById, runId, session?.user?.id]);

  const onNodeOpen = useCallback((nodeId: string) => {
    const runtimeNode = flowInstance?.getNode(nodeId);
    const isPendingInputNode = waitingForInput && pendingInputNodeId === nodeId;
    console.log(
      `[App][Node] click ${JSON.stringify({
        nodeId,
        runtimePos: runtimeNode?.position,
        storedPos: runtimeNode?.position,
        hasOutputCache: Boolean(nodeOutputs[nodeId]?.content),
        isPendingInputNode,
      })}`,
    );

    setSelectedNodeId(nodeId);
    setInspectorMode(isPendingInputNode ? 'waiting' : 'node');
    setInspectorOpen(true);
    if (isPendingInputNode) {
      return;
    }
    const cached = nodeOutputs[nodeId];
    if (!cached || cached.error || !cached.content) {
      void fetchNodeOutput(nodeId);
    }
  }, [fetchNodeOutput, flowInstance, nodeOutputs, pendingInputNodeId, waitingForInput]);

  const effectiveEnableDiagram = useMemo(() => {
    if (runId && status !== 'idle') {
      const configured = runConfigRef.current.enable_diagram;
      if (typeof configured === 'boolean') {
        return configured;
      }
    }
    return enableDiagram;
  }, [enableDiagram, runId, status]);

  const visibleNodesById = useMemo<Record<string, NodeData>>(() => {
    const next: Record<string, NodeData> = {};
    Object.entries(nodesById).forEach(([nodeId, node]) => {
      if (nodeId === 'diagram') {
        if (!effectiveEnableDiagram) {
          return;
        }
        const statusValue = normalizeStatus(node.status);
        const output = (nodeOutputs[nodeId]?.content || '').trim();
        // Diagram 节点仅在启用且有实际输出，或仍在执行中时展示。
        if ((statusValue === 'completed' || statusValue === 'waiting') && !output) {
          return;
        }
      }
      if (normalizeStatus(node.status) === 'skipped') {
        return;
      }
      next[nodeId] = node;
    });
    return next;
  }, [effectiveEnableDiagram, nodeOutputs, nodesById]);

  const targetFlowNodes = useMemo<Node<FlowCardData>[]>(() => {
    const orderedIds = sortNodeIds(Object.keys(visibleNodesById));
    return orderedIds.map(nodeId => {
      const raw = visibleNodesById[nodeId];
      const baseKey = getBaseNodeKey(nodeId);
      const def = NODE_DEFINITIONS[baseKey] || {
        name: raw?.node_name || nodeId,
        icon: <FileTextOutlined />,
        color: '#6b7b8f',
        description: '节点输出',
      };
      const iter = raw?.iteration ?? extractIteration(nodeId);

      return {
        id: nodeId,
        type: 'workflowNode',
        position: getNodePosition(nodeId),
        data: {
          nodeId,
          name: raw?.node_name || def.name,
          icon: def.icon,
          color: def.color,
          description: def.description,
          status: normalizeStatus(raw?.status),
          message: raw?.message || '等待执行...',
          iteration: iter,
          onOpen: onNodeOpen,
        },
      };
    });
  }, [onNodeOpen, visibleNodesById]);

  const flowEdges = useMemo<Edge[]>(() => {
    return buildEdges(visibleNodesById);
  }, [visibleNodesById]);

  useEffect(() => {
    setCanvasNodes(prev => {
      const prevMap = new Map(prev.map(node => [node.id, node]));
      return targetFlowNodes.map(node => {
        const prevNode = prevMap.get(node.id);
        if (!prevNode) {
          return node;
        }
        const preservedPos = isValidCanvasPosition(prevNode.position) ? clampPosition(prevNode.position) : node.position;
        return {
          ...node,
          position: preservedPos,
          selected: prevNode.selected,
          dragging: prevNode.dragging,
        };
      });
    });
  }, [targetFlowNodes]);

  const onFlowNodesChange = useCallback((changes: NodeChange[]) => {
    setCanvasNodes(prev => {
      const next = applyNodeChanges(changes, prev).map(node => ({
        ...node,
        position: isValidCanvasPosition(node.position) ? clampPosition(node.position) : node.position,
      }));

      const positionChanges = changes
        .filter(change => change.type === 'position')
        .map(change => ({
          id: change.id,
          dragging: (change as { dragging?: boolean }).dragging,
          position: change.position,
        }));

      if (positionChanges.length > 0) {
        console.log(`[App][Flow] onNodesChange ${JSON.stringify({ positionChanges })}`);
      }
      return next;
    });
  }, []);

  const fitWorkflowView = useCallback(() => {
    if (!flowInstance) {
      return;
    }
    const runtimeNodes = flowInstance.getNodes();
    if (!runtimeNodes.length) {
      return;
    }
    const bounds = getNodesBounds(runtimeNodes);
    flowInstance.fitBounds(bounds, { padding: 0.22, duration: 420 });
  }, [flowInstance]);

  const zoomInCanvas = useCallback(() => {
    flowInstance?.zoomIn({ duration: 180 });
  }, [flowInstance]);

  const zoomOutCanvas = useCallback(() => {
    flowInstance?.zoomOut({ duration: 180 });
  }, [flowInstance]);

  const resetNodeLayout = useCallback(() => {
    setCanvasNodes(targetFlowNodes);
    window.setTimeout(() => {
      fitWorkflowView();
    }, 50);
    addLog('🧭 已重置节点位置并重新定位视图', 'info');
  }, [addLog, fitWorkflowView, targetFlowNodes]);

  useEffect(() => {
    if (logBodyRef.current) {
      logBodyRef.current.scrollTop = logBodyRef.current.scrollHeight;
    }
  }, [logs]);

  useEffect(() => {
    if (canvasNodes.length === 0) {
      return;
    }
    const snapshot = canvasNodes.map(node => ({
      id: node.id,
      x: Math.round(node.position.x),
      y: Math.round(node.position.y),
    }));
    const invalid = snapshot.filter(node => !Number.isFinite(node.x) || !Number.isFinite(node.y));
    console.log(
      `[App][Flow] nodes snapshot ${JSON.stringify({
        count: canvasNodes.length,
        nodes: snapshot,
        invalid_count: invalid.length,
      })}`,
    );
  }, [canvasNodes]);

  useEffect(() => {
    if (restoredFromStorageRef.current) {
      return;
    }
    restoredFromStorageRef.current = true;
    const forceNew = (searchParams.get('new') || '').trim() === '1';
    const queryRunId = (searchParams.get('run_id') || '').trim();

    if (forceNew && !queryRunId) {
      localStorage.removeItem('currentRunId');
      setRunId(null);
      runIdRef.current = null;
      setNodesById({});
      setCanvasNodes([]);
      setNodeOutputs({});
      setSelectedNodeId(null);
      setStatus('idle');
      setWaitingForInput(false);
      setPendingInputNodeId(null);
      waitingDetailSignatureRef.current = '';
      return;
    }

    if (queryRunId && session?.user?.id) {
      (async () => {
        try {
          const [runRecord, runNodes] = await Promise.all([
            getArticleRun(session.user.id, queryRunId),
            listArticleRunNodes(session.user.id, queryRunId, { includeOutput: true }),
          ]);
          if (!runRecord) {
            addLog(`⚠️ 未找到 run_id=${queryRunId} 的历史记录`, 'warning');
            return;
          }

          setMode(runRecord.mode === 'interactive' ? 'interactive' : 'auto');
          setTitle(runRecord.title || '');
          setTopic(runRecord.topic || '');
          setPrompt(runRecord.prompt || '');
          setSourceFileList([]);
          setCoverFileList([]);
          setSourceFileHint(runRecord.source_filename || '');
          setCoverFileHint(runRecord.cover_filename || '');
          setTheme(runRecord.theme || 'default');
          setPublish(Boolean(runRecord.publish));
          setTargetWords(runRecord.target_words ?? null);
          setLang(runRecord.lang || 'zh');
          setMaxIters(runRecord.max_iters ?? 3);
          setEnableSearch(Boolean(runRecord.enable_search));
          setEnableDiagram(Boolean(runRecord.enable_diagram));
          setAutoTitle(Boolean(runRecord.auto_title));

          runConfigRef.current = {
            title: runRecord.title,
            topic: runRecord.topic,
            prompt: runRecord.prompt,
            mode: runRecord.mode,
            publish: runRecord.publish,
            theme: runRecord.theme,
            lang: runRecord.lang,
            target_words: runRecord.target_words,
            max_iters: runRecord.max_iters,
            enable_search: runRecord.enable_search,
            enable_diagram: runRecord.enable_diagram,
            auto_title: runRecord.auto_title,
            source_filename: runRecord.source_filename,
            cover_filename: runRecord.cover_filename,
          };

          const restoredNodes: Record<string, NodeData> = {};
          const restoredOutputs: Record<string, { loading: boolean; content?: string; error?: string }> = {};
          runNodes.forEach(row => {
            restoredNodes[row.node_id] = {
              node_id: row.node_id,
              node_name: row.node_name || row.node_id,
              order: getNodeStage(row.node_id),
              status: normalizeStatus(row.status as NodeData['status']),
              message: row.message || '',
              iteration: row.iteration ?? undefined,
              timestamp: row.updated_at || row.created_at || new Date().toISOString(),
            };
            if (row.output_markdown !== null && row.output_markdown !== undefined) {
              restoredOutputs[row.node_id] = {
                loading: false,
                content: row.output_markdown,
              };
            }
          });

          if (!restoredOutputs.planner && runRecord.outline_markdown) {
            restoredOutputs.planner = {
              loading: false,
              content: runRecord.outline_markdown,
            };
          }
          if (!restoredOutputs.final && runRecord.final_markdown) {
            restoredOutputs.final = {
              loading: false,
              content: runRecord.final_markdown,
            };
          }

          if (Object.keys(restoredNodes).length === 0) {
            try {
              const cachedRaw = localStorage.getItem(getRunNodesCacheKey(queryRunId));
              if (cachedRaw) {
                const cachedNodes = JSON.parse(cachedRaw) as Record<string, NodeData>;
                if (cachedNodes && typeof cachedNodes === 'object') {
                  Object.assign(restoredNodes, cachedNodes);
                }
              }
            } catch {
              // ignore parse/storage errors
            }
          }

          setNodesById(restoredNodes);
          setNodeOutputs(restoredOutputs);
          const firstNodeId = sortNodeIds(Object.keys(restoredNodes))[0];
          if (firstNodeId) {
            setSelectedNodeId(firstNodeId);
          }

          setRunId(queryRunId);
          runIdRef.current = queryRunId;
          localStorage.setItem('currentRunId', queryRunId);
          const mappedStatus = mapRunStatusToAppStatus(runRecord.status);
          setStatus(mappedStatus);
          addLog(`✅ 已加载历史任务: ${queryRunId}`, 'success');

          if (mappedStatus === 'running' || mappedStatus === 'waiting') {
            startStatusPolling(queryRunId);
            connectWebSocket(queryRunId);
          }
        } catch (error) {
          addLog(`❌ 加载历史任务失败: ${error instanceof Error ? error.message : 'unknown'}`, 'error');
        }
      })();
      return;
    }

    const savedRunId = localStorage.getItem('currentRunId');
    if (!savedRunId) {
      return;
    }

    fetch(`/api/pipeline/${savedRunId}/status`)
      .then(res => {
        if (!res.ok) {
          throw new Error('run_not_found');
        }
        return res.json();
      })
      .then(data => {
        if (data.status !== 'running' && data.status !== 'waiting_for_input' && data.status !== 'stopped') {
          localStorage.removeItem('currentRunId');
          return;
        }

        const requestCfg = data.request || {};
        setMode(requestCfg.interactive ? 'interactive' : 'auto');
        setTitle(requestCfg.title || '');
        setTopic(requestCfg.topic || '');
        setPrompt(requestCfg.prompt || '');
        setSourceFileList([]);
        setCoverFileList([]);
        setSourceFileHint(requestCfg.source_filename || basename(requestCfg.source_path) || '');
        setCoverFileHint(requestCfg.cover_filename || basename(requestCfg.cover) || '');
        setTheme(requestCfg.theme || 'default');
        setPublish(Boolean(requestCfg.publish));
        setTargetWords(requestCfg.target_words ?? null);
        setLang(requestCfg.lang || 'zh');
        setMaxIters(Number.isFinite(requestCfg.max_iters) ? requestCfg.max_iters : 3);
        setEnableSearch(requestCfg.enable_search ?? true);
        setEnableDiagram(requestCfg.enable_diagram ?? true);
        setAutoTitle(requestCfg.auto_title ?? false);
        const requestModelConfigs = normalizeModelConfigsInput(requestCfg.model_configs);
        if (requestModelConfigs.length > 0) {
          setModelConfigs(prev => {
            const prevApiKeyById = new Map(prev.map(item => [item.id, item.api_key]));
            return requestModelConfigs.map(item => ({
              ...item,
              api_key: prevApiKeyById.get(item.id) || '',
            }));
          });
          setDefaultModelId(ensureDefaultModelId(requestModelConfigs, requestCfg.default_model_id));
          setAgentModels(normalizeAgentModelsInput(requestCfg.agent_models));
        }

        runConfigRef.current = {
          title: requestCfg.title || null,
          topic: requestCfg.topic || null,
          prompt: requestCfg.prompt || null,
          mode: requestCfg.interactive ? 'interactive' : 'auto',
          publish: Boolean(requestCfg.publish),
          theme: requestCfg.theme || 'default',
          lang: requestCfg.lang || 'zh',
          target_words: requestCfg.target_words ?? null,
          max_iters: Number.isFinite(requestCfg.max_iters) ? requestCfg.max_iters : 3,
          enable_search: requestCfg.enable_search ?? true,
          enable_diagram: requestCfg.enable_diagram ?? true,
          auto_title: requestCfg.auto_title ?? false,
          source_filename: requestCfg.source_filename || basename(requestCfg.source_path) || null,
          cover_filename: requestCfg.cover_filename || basename(requestCfg.cover) || null,
        };

        const restoredNodes: Record<string, NodeData> = {};
        if (Array.isArray(data.nodes)) {
          data.nodes.forEach((node: NodeData) => {
            restoredNodes[node.node_id] = node;
          });
        }
        if (Object.keys(restoredNodes).length === 0) {
          try {
            const cachedRaw = localStorage.getItem(getRunNodesCacheKey(savedRunId));
            if (cachedRaw) {
              const cachedNodes = JSON.parse(cachedRaw) as Record<string, NodeData>;
              if (cachedNodes && typeof cachedNodes === 'object') {
                Object.assign(restoredNodes, cachedNodes);
              }
            }
          } catch {
            // ignore parse/storage errors
          }
        }

        if (data.status === 'waiting_for_input') {
          const pendingId = data.node_id || inferNodeIdFromStepName(data.step_name) || 'current';
          const waitingTitle = data.step_name || '等待确认';
          const waitingOutput = data.step_output || '';
          waitingDetailSignatureRef.current = `${pendingId}::${waitingTitle}::${waitingOutput}`;
          if (pendingId !== 'current' && !restoredNodes[pendingId]) {
            restoredNodes[pendingId] = {
              node_id: pendingId,
              node_name: data.step_name || pendingId,
              order: getNodeStage(pendingId),
              status: 'completed',
              message: '等待人工确认',
              timestamp: new Date().toISOString(),
            };
          }
          setStatus('waiting');
          setWaitingForInput(true);
          setPendingInputNodeId(pendingId);
          setInspectorMode('waiting');
          setInspectorOpen(true);
          if (pendingId !== 'current') {
            setSelectedNodeId(pendingId);
          }
          setEditableStepContent(waitingOutput);
          setDetailContent({
            title: waitingTitle,
            content: waitingOutput,
            nodeId: pendingId,
          });
          void persistRunRecord(savedRunId, 'waiting_for_input');
        } else if (data.status === 'stopped') {
          setStatus('stopped');
          setWaitingForInput(false);
          setPendingInputNodeId(null);
          waitingDetailSignatureRef.current = '';
          void persistRunRecord(savedRunId, 'stopped');
        } else {
          setStatus('running');
          waitingDetailSignatureRef.current = '';
          void persistRunRecord(savedRunId, 'running');
        }

        setNodesById(restoredNodes);
        setRunId(savedRunId);
        runIdRef.current = savedRunId;
        startStatusPolling(savedRunId);

        connectWebSocket(savedRunId);
        addLog('✅ 已恢复之前的运行状态', 'success');
      })
      .catch(() => {
        try {
          const cachedRaw = localStorage.getItem(getRunNodesCacheKey(savedRunId));
          if (!cachedRaw) {
            localStorage.removeItem('currentRunId');
            return;
          }
          const cachedNodes = JSON.parse(cachedRaw) as Record<string, NodeData>;
          if (!cachedNodes || typeof cachedNodes !== 'object' || Object.keys(cachedNodes).length === 0) {
            localStorage.removeItem('currentRunId');
            return;
          }
          setNodesById(cachedNodes);
          setRunId(savedRunId);
          runIdRef.current = savedRunId;
          setStatus('stopped');
          addLog('⚠️ 状态接口不可用，已从本地缓存恢复节点', 'warning');
        } catch {
          localStorage.removeItem('currentRunId');
        }
      });
  }, [addLog, connectWebSocket, getRunNodesCacheKey, persistRunRecord, searchParams, session?.user?.id, startStatusPolling]);

  useEffect(() => {
    if (!runId || (status !== 'running' && status !== 'waiting')) {
      clearStatusPolling();
      return;
    }
    startStatusPolling(runId);
    return () => {
      clearStatusPolling();
    };
  }, [clearStatusPolling, runId, startStatusPolling, status]);

  useEffect(() => {
    if (canvasNodes.length > 0 && flowInstance) {
      fitWorkflowView();
    }
  }, [canvasNodes.length, fitWorkflowView, flowInstance]);

  const statusTag = useMemo(() => {
    const config: Record<AppStatus, { color: string; text: string; icon: React.ReactNode }> = {
      idle: { color: 'default', text: '等待开始', icon: <ClockCircleOutlined /> },
      running: { color: '#1f8f72', text: '执行中', icon: <LoadingOutlined spin /> },
      completed: { color: 'success', text: '已完成', icon: <CheckCircleOutlined /> },
      error: { color: 'error', text: '错误', icon: <ExclamationCircleOutlined /> },
      stopped: { color: 'warning', text: '已停止', icon: <StopOutlined /> },
      waiting: { color: '#3f9d88', text: '等待确认', icon: <ClockCircleOutlined /> },
    };
    const current = config[status];
    return (
      <Tag color={current.color} icon={current.icon}>
        {current.text}
      </Tag>
    );
  }, [status]);

  const selectedNode = useMemo<NodeData | null>(() => {
    if (!selectedNodeId) {
      return null;
    }
    return visibleNodesById[selectedNodeId] || nodesById[selectedNodeId] || null;
  }, [nodesById, selectedNodeId, visibleNodesById]);

  const selectedOutput = selectedNodeId ? nodeOutputs[selectedNodeId] : undefined;

  const inspectorTitle = useMemo(() => {
    if (inspectorMode === 'waiting' && detailContent?.title) {
      return detailContent.title;
    }
    if (selectedNode?.node_name) {
      return selectedNode.node_name;
    }
    if (selectedNodeId) {
      return selectedNodeId;
    }
    return '节点输出';
  }, [detailContent?.title, inspectorMode, selectedNode, selectedNodeId]);

  const inspectorMarkdown = useMemo(() => {
    if (inspectorMode === 'waiting') {
      return detailContent?.content || '';
    }
    return selectedOutput?.content || '';
  }, [detailContent?.content, inspectorMode, selectedOutput?.content]);

  const inspectorHtml = useMemo(() => {
    if (editingStep || !inspectorMarkdown.trim()) {
      return '';
    }
    return renderMarkdown(inspectorMarkdown);
  }, [editingStep, inspectorMarkdown]);

  const refreshInspectorNodeOutput = useCallback(() => {
    if (!selectedNodeId) {
      return;
    }
    void fetchNodeOutput(selectedNodeId);
  }, [fetchNodeOutput, selectedNodeId]);

  return (
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: '#1f8f72',
          colorInfo: '#1f8f72',
          colorLink: '#1f8f72',
          borderRadius: 10,
        },
      }}
    >
      <Layout className="app-layout">
        <Header className="app-header">
          <div className="header-left">
            <BranchesOutlined className="logo-icon" />
            <Title level={4} style={{ margin: 0, color: '#1d2a3b' }}>
              WeChat Workflow Canvas
            </Title>
          </div>
          <div className="header-right">
            {runId && <Badge color="#2fa66a" text={<span className="run-id">Run: {runId}</span>} />}
            {statusTag}
            <Tag icon={<UserOutlined />} color="default">
              {session?.user
                ? (session.user.user_metadata?.display_name as string | undefined) || session.user.email || 'Current User'
                : '访客模式'}
            </Tag>
            <Button size="small" icon={<SettingOutlined />} onClick={() => setModelSettingOpen(true)}>
              模型设置
            </Button>
            <Button size="small" icon={<HomeOutlined />} onClick={() => navigate('/')}>
              首页
            </Button>
            {isTerminal && (
              <Button size="small" type="primary" onClick={() => navigate('/')}>
                新建任务
              </Button>
            )}
            {session?.user && (
              <Button
                size="small"
                icon={<LogoutOutlined />}
                onClick={() => {
                  void onSignOut();
                }}
              >
                退出
              </Button>
            )}
          </div>
        </Header>

        <Layout className="workspace-layout">
          <Sider
            width={360}
            className="config-sider"
            collapsible
            collapsed={leftPanelCollapsed}
            collapsedWidth={0}
            trigger={null}
          >
            <div className="config-panel">
              <div className="config-section">
                <div className="section-title">
                  <SettingOutlined /> 运行模式
                </div>
                <div className="mode-buttons">
                  <Button
                    type={mode === 'auto' ? 'primary' : 'default'}
                    onClick={() => setMode('auto')}
                    disabled={configReadonly}
                    block
                  >
                    自动模式
                  </Button>
                  <Button
                    type={mode === 'interactive' ? 'primary' : 'default'}
                    onClick={() => setMode('interactive')}
                    disabled={configReadonly}
                    block
                  >
                    交互模式
                  </Button>
                </div>
              </div>

              <Collapse
                className="config-collapse"
                defaultActiveKey={['input', 'publish', 'gen']}
                items={[
                  {
                    key: 'input',
                    label: (
                      <span>
                        <FileTextOutlined /> 内容输入
                      </span>
                    ),
                    children: (
                      <>
                        <div className="form-item">
                          <label>文章标题</label>
                          <Input
                            placeholder="可选，留空可自动生成"
                            value={title}
                            onChange={e => setTitle(e.target.value)}
                            disabled={configReadonly}
                          />
                        </div>
                        <div className="form-item">
                          <label>主题 Topic</label>
                          <Input
                            placeholder="可选，不填时使用标题"
                            value={topic}
                            onChange={e => setTopic(e.target.value)}
                            disabled={configReadonly}
                          />
                        </div>
                        <div className="form-item">
                          <label>
                            指令 Prompt <span className="required">*</span>
                          </label>
                          <TextArea
                            placeholder="输入生成目标、写作要求、风格偏好等"
                            value={prompt}
                            onChange={e => setPrompt(e.target.value)}
                            disabled={configReadonly}
                            rows={4}
                            showCount
                          />
                        </div>
                        <div className="form-item">
                          <label>Source 文件</label>
                          <Upload
                            beforeUpload={() => false}
                            maxCount={1}
                            fileList={sourceFileList}
                            onChange={({ fileList }) => setSourceFileList(fileList.slice(-1))}
                            disabled={configReadonly}
                            accept=".md,.markdown,.txt,.json,.csv,.pdf,.doc,.docx"
                          >
                            <Button icon={<UploadOutlined />} disabled={configReadonly}>
                              上传 Source
                            </Button>
                          </Upload>
                          {sourceFileHint && sourceFileList.length === 0 && (
                            <div className="upload-hint">已恢复文件: {sourceFileHint}</div>
                          )}
                        </div>
                      </>
                    ),
                  },
                  {
                    key: 'publish',
                    label: (
                      <span>
                        <SendOutlined /> 发布设置
                      </span>
                    ),
                    children: (
                      <>
                        <div className="switch-item">
                          <span>发布到公众号草稿箱</span>
                          <Switch checked={publish} onChange={setPublish} disabled={configReadonly} />
                        </div>
                        <div className="form-item">
                          <label>发布主题</label>
                          <Select
                            value={theme}
                            onChange={setTheme}
                            disabled={configReadonly || !publish}
                            loading={themeLoading}
                            options={themeOptions.map(item => ({
                              value: item.id,
                              label: `${item.name} (${item.id})`,
                            }))}
                            placeholder="选择 wenyan-mcp 主题"
                          />
                          {publish && (
                            <div className="theme-desc">
                              {themeOptions.find(item => item.id === theme)?.description || '暂无主题说明'}
                            </div>
                          )}
                        </div>
                        <div className="form-item">
                          <label>封面图（可选）</label>
                          <Upload
                            beforeUpload={() => false}
                            maxCount={1}
                            fileList={coverFileList}
                            onChange={({ fileList }) => setCoverFileList(fileList.slice(-1))}
                            disabled={configReadonly}
                            accept="image/*"
                          >
                            <Button icon={<UploadOutlined />} disabled={configReadonly}>
                              上传封面图
                            </Button>
                          </Upload>
                          {coverFileHint && coverFileList.length === 0 && (
                            <div className="upload-hint">已恢复文件: {coverFileHint}</div>
                          )}
                        </div>
                      </>
                    ),
                  },
                  {
                    key: 'gen',
                    label: (
                      <span>
                        <SettingOutlined /> 生成参数
                      </span>
                    ),
                    children: (
                      <>
                        <div className="form-row">
                          <div className="form-item">
                            <label>目标字数</label>
                            <InputNumber
                              value={targetWords}
                              onChange={v => setTargetWords(typeof v === 'number' ? v : null)}
                              disabled={configReadonly}
                              style={{ width: '100%' }}
                              min={300}
                              max={20000}
                              placeholder="如 4000"
                            />
                          </div>
                          <div className="form-item">
                            <label>语言</label>
                            <Select
                              value={lang}
                              onChange={setLang}
                              disabled={configReadonly}
                              options={[
                                { value: 'zh', label: '中文' },
                                { value: 'en', label: 'English' },
                              ]}
                            />
                          </div>
                        </div>
                        <div className="form-item">
                          <label>最大迭代轮数</label>
                          <InputNumber
                            value={maxIters}
                            onChange={v => setMaxIters(typeof v === 'number' ? v : 3)}
                            disabled={configReadonly}
                            style={{ width: '100%' }}
                            min={1}
                            max={10}
                          />
                        </div>
                        <div className="switch-item">
                          <span>启用网页搜索</span>
                          <Switch checked={enableSearch} onChange={setEnableSearch} disabled={configReadonly} />
                        </div>
                        <div className="switch-item">
                          <span>启用图示规划</span>
                          <Switch checked={enableDiagram} onChange={setEnableDiagram} disabled={configReadonly} />
                        </div>
                        <div className="switch-item">
                          <span>自动生成标题</span>
                          <Switch checked={autoTitle} onChange={setAutoTitle} disabled={configReadonly} />
                        </div>
                      </>
                    ),
                  },
                ]}
              />

              <div className="action-buttons">
                {canStopPipeline ? (
                  <Button danger size="large" icon={<StopOutlined />} onClick={stopPipeline} block>
                    停止执行
                  </Button>
                ) : status === 'stopped' && runId ? (
                  <Button type="primary" size="large" icon={<PlayCircleOutlined />} onClick={resumePipeline} block>
                    继续运行
                  </Button>
                ) : canStartPipeline ? (
                  <Button
                    type="primary"
                    size="large"
                    icon={<PlayCircleOutlined />}
                    onClick={startPipeline}
                    disabled={!prompt.trim() && sourceFileList.length === 0}
                    block
                  >
                    开始执行
                  </Button>
                ) : (
                  <Button size="large" icon={<StopOutlined />} disabled block>
                    任务已结束
                  </Button>
                )}
              </div>
            </div>
          </Sider>

          <Content className="main-content">
            <div className="canvas-toolbar">
              <Tooltip title={leftPanelCollapsed ? '展开参数面板' : '收起参数面板'}>
                <Button
                  icon={leftPanelCollapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
                  onClick={() => setLeftPanelCollapsed(prev => !prev)}
                  size="small"
                />
              </Tooltip>
              <Tooltip title="放大">
                <Button icon={<PlusOutlined />} onClick={zoomInCanvas} size="small" />
              </Tooltip>
              <Tooltip title="缩小">
                <Button icon={<MinusOutlined />} onClick={zoomOutCanvas} size="small" />
              </Tooltip>
              <Tooltip title="定位全部节点">
                <Button icon={<ReloadOutlined />} onClick={fitWorkflowView} size="small" />
              </Tooltip>
              <Tooltip title="重置节点布局">
                <Button icon={<BranchesOutlined />} onClick={resetNodeLayout} size="small" />
              </Tooltip>
              <Tooltip title={logCollapsed ? '展开日志' : '收起日志'}>
                <Button
                  icon={logCollapsed ? <PlusOutlined /> : <MinusOutlined />}
                  onClick={() => setLogCollapsed(prev => !prev)}
                  size="small"
                  disabled={logs.length === 0}
                />
              </Tooltip>
              <Tooltip title={inspectorOpen ? '关闭输出面板' : '打开输出面板'}>
                <Button
                  icon={<FileTextOutlined />}
                  onClick={() => setInspectorOpen(prev => !prev)}
                  size="small"
                  type={inspectorOpen ? 'primary' : 'default'}
                  disabled={!selectedNodeId && !(waitingForInput && detailContent)}
                />
              </Tooltip>
            </div>

            <div className="flow-canvas">
              {canvasNodes.length === 0 && (
                <div className="empty-canvas-hint">
                  <div className="empty-canvas-title">工作流尚未开始</div>
                  <div className="empty-canvas-desc">点击左侧“开始执行”后，节点将按实际执行步骤依次出现</div>
                </div>
              )}

              <ReactFlow
                nodes={canvasNodes}
                edges={flowEdges}
                nodeTypes={nodeTypes}
                onNodesChange={onFlowNodesChange}
                onInit={setFlowInstance}
                fitView
                nodesDraggable
                proOptions={{ hideAttribution: true }}
              >
                <MiniMap
                  position="bottom-right"
                  pannable
                  zoomable
                  style={{ width: 190, height: 118 }}
                  nodeStrokeWidth={2}
                  nodeColor={node => {
                    const statusValue = (node.data as FlowCardData).status;
                    if (statusValue === 'completed') {
                      return '#2fa66a';
                    }
                    if (statusValue === 'running') {
                      return '#1f8f72';
                    }
                    if (statusValue === 'error') {
                      return '#ff4d4f';
                    }
                    if (statusValue === 'skipped') {
                      return '#f0ad4e';
                    }
                    return '#8f9eb2';
                  }}
                />
                <Background variant={BackgroundVariant.Dots} color="#c7d1df" gap={20} size={1.45} />
              </ReactFlow>
            </div>

            {logs.length > 0 && (
              <div className={`log-panel ${logCollapsed ? 'collapsed' : ''}`}>
                <div className="log-header">
                  <Text strong>执行日志</Text>
                  <Space size={4}>
                    <Button size="small" type="text" onClick={() => setLogCollapsed(prev => !prev)}>
                      {logCollapsed ? '展开' : '收起'}
                    </Button>
                    <Button size="small" type="text" onClick={() => setLogs([])}>
                      清空
                    </Button>
                  </Space>
                </div>
                {!logCollapsed && (
                  <div className="log-body" ref={logBodyRef}>
                    {logs.map(log => (
                      <div key={log.id} className={`log-item log-${log.level}`}>
                        <span className="log-time">{log.timestamp}</span>
                        <span className="log-message">{log.message}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </Content>

          <Sider
            width={440}
            className="inspector-sider"
            collapsible
            collapsed={!inspectorOpen}
            collapsedWidth={0}
            trigger={null}
          >
            <div className="inspector-panel">
              <div className="inspector-header">
                <div className="inspector-header-main">
                  <div className="inspector-title">{inspectorTitle}</div>
                  <div className="inspector-subtitle">
                    {inspectorMode === 'waiting' ? '人工确认节点' : `节点 ID: ${selectedNodeId || '-'}`}
                  </div>
                </div>
                <Button
                  icon={<CloseOutlined />}
                  onClick={() => {
                    setInspectorOpen(false);
                    setEditingStep(false);
                  }}
                  type="text"
                  size="small"
                >
                  关闭
                </Button>
              </div>

              <div className="inspector-body">
                {inspectorMode === 'waiting' ? (
                  <>
                    {waitingForInput && detailContent?.nodeId === pendingInputNodeId && (
                      <div className="inspector-actions">
                        <Button
                          icon={<EditOutlined />}
                          onClick={() => setEditingStep(prev => !prev)}
                          type={editingStep ? 'primary' : 'default'}
                        >
                          {editingStep ? '取消编辑' : '编辑'}
                        </Button>
                        <Button
                          type="primary"
                          icon={<SendOutlined />}
                          onClick={() => continuePipeline(editingStep ? editableStepContent : undefined)}
                        >
                          {editingStep ? '保存并继续' : '继续执行'}
                        </Button>
                      </div>
                    )}

                    {editingStep ? (
                      <TextArea
                        value={editableStepContent}
                        onChange={e => setEditableStepContent(e.target.value)}
                        autoSize={{ minRows: 16, maxRows: 28 }}
                      />
                    ) : inspectorHtml ? (
                      <div className="markdown-rendered" dangerouslySetInnerHTML={{ __html: inspectorHtml }} />
                    ) : (
                      <div className="inspector-empty">当前节点暂无可展示内容</div>
                    )}
                  </>
                ) : (
                  <>
                    <div className="inspector-meta">
                      {selectedNode && (
                        <Tag
                          color={
                            normalizeStatus(selectedNode.status) === 'completed'
                              ? 'success'
                              : normalizeStatus(selectedNode.status) === 'running'
                                ? '#1f8f72'
                                : 'default'
                          }
                        >
                          {NODE_STATUS_TEXT[normalizeStatus(selectedNode.status)]}
                        </Tag>
                      )}
                      {typeof selectedNode?.iteration === 'number' && <Tag color="#2f9a7f">第 {selectedNode.iteration} 轮</Tag>}
                      {selectedNodeId && (
                        <Button size="small" type="text" icon={<ReloadOutlined />} onClick={refreshInspectorNodeOutput}>
                          刷新输出
                        </Button>
                      )}
                    </div>

                    {!selectedNodeId && <div className="inspector-empty">点击任意节点可在此查看 Markdown 输出。</div>}

                    {selectedNodeId && selectedOutput?.loading && <div className="inspector-loading">正在加载节点输出...</div>}

                    {selectedNodeId && !selectedOutput?.loading && !inspectorHtml && selectedOutput?.error && (
                      <div className="inspector-error">
                        <div>{selectedOutput.error}</div>
                        <Button type="link" size="small" onClick={refreshInspectorNodeOutput}>
                          重试加载
                        </Button>
                      </div>
                    )}

                    {selectedNodeId && !selectedOutput?.loading && inspectorHtml && (
                      <div className="markdown-rendered" dangerouslySetInnerHTML={{ __html: inspectorHtml }} />
                    )}

                    {selectedNodeId && !selectedOutput?.loading && !selectedOutput?.error && !inspectorHtml && (
                      <div className="inspector-empty">该节点输出尚不可用，请等待节点执行完成后再查看。</div>
                    )}
                  </>
                )}
              </div>
            </div>
          </Sider>
        </Layout>
      </Layout>

      <Modal
        title="模型设置"
        open={modelSettingOpen}
        onCancel={() => setModelSettingOpen(false)}
        width={860}
        footer={[
          <Button key="close" type="primary" onClick={() => setModelSettingOpen(false)}>
            完成
          </Button>,
        ]}
      >
        <div className="model-settings-toolbar">
          <Space size={8} wrap>
            <Select
              value={selectedPresetKey || undefined}
              options={MODEL_PRESETS.map(item => ({ value: item.key, label: item.label }))}
              onChange={setSelectedPresetKey}
              style={{ minWidth: 240 }}
              disabled={configReadonly || MODEL_PRESETS.length === 0}
              placeholder="选择常用模型预置"
            />
            <Button icon={<PlusOutlined />} onClick={addPresetModelConfig} disabled={configReadonly || MODEL_PRESETS.length === 0}>
              添加预置配置
            </Button>
            <Button onClick={addModelConfig} disabled={configReadonly}>
              新增空白配置
            </Button>
          </Space>
          <div className="model-settings-default">
            <Text type="secondary">默认配置</Text>
            <Select
              value={defaultModelId || undefined}
              onChange={setDefaultModelId}
              options={modelConfigOptions}
              style={{ minWidth: 280 }}
              disabled={configReadonly || modelConfigOptions.length === 0}
              placeholder="默认使用第一个有效配置"
            />
          </div>
        </div>
        <div className="model-settings-hint">模型配置会保存在当前浏览器本地，刷新后会自动恢复。</div>

        {modelConfigs.length === 0 ? (
          <Empty description="暂无模型配置，点击上方按钮添加" />
        ) : (
          <div className="model-config-list">
            {modelConfigs.map((item, index) => (
              <div className="model-config-card" key={item.id}>
                <div className="model-config-card-head">
                  <Space size={8}>
                    <Text strong>{`配置 ${index + 1}`}</Text>
                    {defaultModelId === item.id && <Tag color="#2f9a7f">默认</Tag>}
                  </Space>
                  <Space size={6}>
                    <Button
                      size="small"
                      icon={<SafetyCertificateOutlined />}
                      loading={Boolean(testingModelMap[item.id])}
                      onClick={() => {
                        void testModelConfig(item.id);
                      }}
                      disabled={configReadonly || !item.model.trim()}
                    >
                      测试
                    </Button>
                    <Button
                      type="text"
                      danger
                      size="small"
                      disabled={configReadonly}
                      onClick={() => removeModelConfig(item.id)}
                    >
                      删除
                    </Button>
                  </Space>
                </div>

                <div className="form-row">
                  <div className="form-item">
                    <label>配置名称</label>
                    <Input
                      value={item.name}
                      onChange={e => upsertModelConfig(item.id, { name: e.target.value })}
                      placeholder="例如：DeepSeek 国内"
                      disabled={configReadonly}
                    />
                  </div>
                  <div className="form-item">
                    <label>Provider（可选）</label>
                    <Input
                      value={item.provider}
                      onChange={e => upsertModelConfig(item.id, { provider: e.target.value })}
                      placeholder="deepseek / openai / aliyun"
                      disabled={configReadonly}
                    />
                  </div>
                </div>

                <div className="form-row">
                  <div className="form-item">
                    <label>Base URL</label>
                    <Input
                      value={item.base_url}
                      onChange={e => upsertModelConfig(item.id, { base_url: e.target.value })}
                      placeholder="例如：https://api.deepseek.com"
                      disabled={configReadonly}
                    />
                  </div>
                  <div className="form-item">
                    <label>
                      Model <span className="required">*</span>
                    </label>
                    <Input
                      value={item.model}
                      onChange={e => upsertModelConfig(item.id, { model: e.target.value })}
                      placeholder="例如：deepseek-chat / gpt-4.1"
                      disabled={configReadonly}
                    />
                  </div>
                </div>

                <div className="form-item">
                  <label>API Key（可选，留空回退服务端环境变量）</label>
                  <Input.Password
                    value={item.api_key}
                    onChange={e => upsertModelConfig(item.id, { api_key: e.target.value })}
                    placeholder="sk-..."
                    disabled={configReadonly}
                    autoComplete="off"
                  />
                </div>

                {modelTestResults[item.id] && (
                  <div className={`model-test-result ${modelTestResults[item.id].ok ? 'success' : 'error'}`}>
                    {modelTestResults[item.id].ok ? '连接成功' : '连接失败'}：
                    {modelTestResults[item.id].message}
                    <span className="model-test-time">
                      {new Date(modelTestResults[item.id].checked_at).toLocaleTimeString()}
                    </span>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        <Divider />

        <div className="form-item">
          <label>按智能体指定模型（未选择则使用默认配置）</label>
          <div className="agent-model-grid">
            {AGENT_MODEL_OPTIONS.map(agent => (
              <div className="agent-model-row" key={agent.key}>
                <Text>{agent.label}</Text>
                <Select
                  allowClear
                  placeholder="默认"
                  value={agentModels[agent.key] || undefined}
                  onChange={value =>
                    setAgentModels(prev => {
                      const next = { ...prev };
                      if (!value) {
                        delete next[agent.key];
                      } else {
                        next[agent.key] = value;
                      }
                      return next;
                    })
                  }
                  options={modelConfigOptions}
                  disabled={configReadonly || modelConfigOptions.length === 0}
                  style={{ minWidth: 260 }}
                />
              </div>
            ))}
          </div>
        </div>
      </Modal>
    </ConfigProvider>
  );
}

export default StudioPage;
