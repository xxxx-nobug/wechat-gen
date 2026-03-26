export interface NodeData {
  node_id: string;
  node_name: string;
  order: number;
  status: 'running' | 'completed' | 'waiting' | 'error' | 'pending' | 'skipped';
  message: string;
  iteration?: number;
  timestamp: string;
}

export interface LogEntry {
  id: string;
  message: string;
  level: 'info' | 'success' | 'error' | 'warning' | 'running';
  timestamp: string;
}

export interface PipelineConfig {
  title: string | null;
  topic: string | null;
  prompt: string | null;
  source_path: string | null;
  cover: string | null;
  theme: string;
  publish: boolean;
  lang: string;
  target_words: number | null;
  max_iters: number;
  enable_search: boolean;
  enable_diagram: boolean;
  auto_title: boolean;
  interactive: boolean;
  source_filename?: string;
  cover_filename?: string;
}

export interface PipelineResult {
  final_path?: string;
  outline?: string;
  final_markdown?: string;
}

export type AppStatus = 'idle' | 'running' | 'completed' | 'error' | 'stopped' | 'waiting';
