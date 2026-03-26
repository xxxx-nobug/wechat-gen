export type ArticleRunStatus =
  | 'initialized'
  | 'running'
  | 'waiting_for_input'
  | 'completed'
  | 'failed'
  | 'stopped';

export type RunMode = 'auto' | 'interactive';

export interface ArticleRunRecord {
  id: string;
  user_id: string;
  run_id: string;
  title: string | null;
  topic: string | null;
  prompt: string | null;
  mode: RunMode;
  status: ArticleRunStatus;
  publish: boolean;
  theme: string | null;
  lang: string | null;
  target_words: number | null;
  max_iters: number | null;
  enable_search: boolean;
  enable_diagram: boolean;
  auto_title: boolean;
  source_filename: string | null;
  cover_filename: string | null;
  final_path: string | null;
  outline_markdown: string | null;
  final_markdown: string | null;
  publish_result: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface ArticleRunUpsertInput {
  user_id: string;
  run_id: string;
  title?: string | null;
  topic?: string | null;
  prompt?: string | null;
  mode?: RunMode;
  status: ArticleRunStatus;
  publish?: boolean;
  theme?: string | null;
  lang?: string | null;
  target_words?: number | null;
  max_iters?: number | null;
  enable_search?: boolean;
  enable_diagram?: boolean;
  auto_title?: boolean;
  source_filename?: string | null;
  cover_filename?: string | null;
  final_path?: string | null;
  outline_markdown?: string | null;
  final_markdown?: string | null;
  publish_result?: Record<string, unknown> | null;
  error_message?: string | null;
}
