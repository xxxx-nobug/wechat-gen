export interface ArticleRunNodeRecord {
  id: string;
  user_id: string;
  run_id: string;
  node_id: string;
  node_name: string | null;
  output_type: string | null;
  iteration: number | null;
  status: 'running' | 'completed' | 'waiting' | 'error' | 'pending' | 'skipped';
  message: string | null;
  output_markdown: string | null;
  output_path: string | null;
  created_at: string;
  updated_at: string;
}

export interface ArticleRunNodeUpsertInput {
  user_id: string;
  run_id: string;
  node_id: string;
  node_name?: string | null;
  output_type?: string | null;
  iteration?: number | null;
  status: 'running' | 'completed' | 'waiting' | 'error' | 'pending' | 'skipped';
  message?: string | null;
  output_markdown?: string | null;
  output_path?: string | null;
}
