import { supabase } from '../lib/supabase';
import type { ArticleRunNodeRecord, ArticleRunNodeUpsertInput } from '../types/run-node';

const TABLE = 'article_run_nodes';
const LIST_COLUMNS = [
  'id',
  'user_id',
  'run_id',
  'node_id',
  'node_name',
  'output_type',
  'iteration',
  'status',
  'message',
  'output_path',
  'created_at',
  'updated_at',
].join(',');

const assertSupabase = () => {
  if (!supabase) {
    throw new Error('Supabase 未配置，请先设置 VITE_SUPABASE_URL 和 VITE_SUPABASE_ANON_KEY');
  }
  return supabase;
};

export const listArticleRunNodes = async (
  userId: string,
  runId: string,
  options?: { includeOutput?: boolean },
): Promise<ArticleRunNodeRecord[]> => {
  const client = assertSupabase();
  const selectColumns = options?.includeOutput ? `${LIST_COLUMNS},output_markdown` : LIST_COLUMNS;
  const { data, error } = await client
    .from(TABLE)
    .select(selectColumns)
    .eq('user_id', userId)
    .eq('run_id', runId)
    .order('created_at', { ascending: true })
    .limit(500);

  if (error) {
    throw error;
  }

  const rows = (data || []) as unknown as Array<Partial<ArticleRunNodeRecord>>;
  return rows.map(
    row =>
      ({
        ...(row as Partial<ArticleRunNodeRecord>),
        output_markdown:
          typeof (row as Partial<ArticleRunNodeRecord>).output_markdown === 'string'
            ? (row as Partial<ArticleRunNodeRecord>).output_markdown
            : null,
      }) as ArticleRunNodeRecord,
  );
};

export const getArticleRunNodeOutput = async (
  userId: string,
  runId: string,
  nodeId: string,
): Promise<string | null> => {
  const client = assertSupabase();
  const { data, error } = await client
    .from(TABLE)
    .select('output_markdown')
    .eq('user_id', userId)
    .eq('run_id', runId)
    .eq('node_id', nodeId)
    .maybeSingle();

  if (error) {
    throw error;
  }

  if (!data || typeof data !== 'object') {
    return null;
  }
  const markdown = (data as { output_markdown?: string | null }).output_markdown;
  return typeof markdown === 'string' ? markdown : null;
};

export const upsertArticleRunNode = async (payload: ArticleRunNodeUpsertInput): Promise<void> => {
  const client = assertSupabase();
  const { error } = await client.from(TABLE).upsert(payload, {
    onConflict: 'user_id,run_id,node_id',
  });

  if (error) {
    throw error;
  }
};
