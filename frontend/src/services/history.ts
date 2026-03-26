import { supabase } from '../lib/supabase';
import type { ArticleRunRecord, ArticleRunUpsertInput } from '../types/history';

const TABLE = 'article_runs';
const LIST_COLUMNS = [
  'id',
  'user_id',
  'run_id',
  'title',
  'topic',
  'prompt',
  'mode',
  'status',
  'publish',
  'theme',
  'lang',
  'target_words',
  'max_iters',
  'enable_search',
  'enable_diagram',
  'auto_title',
  'source_filename',
  'cover_filename',
  'final_path',
  'error_message',
  'created_at',
  'updated_at',
].join(',');

const assertSupabase = () => {
  if (!supabase) {
    throw new Error('Supabase 未配置，请先设置 VITE_SUPABASE_URL 和 VITE_SUPABASE_ANON_KEY');
  }
  return supabase;
};

export const listArticleRuns = async (userId: string): Promise<ArticleRunRecord[]> => {
  const client = assertSupabase();
  const { data, error } = await client
    .from(TABLE)
    .select(LIST_COLUMNS)
    .eq('user_id', userId)
    .order('created_at', { ascending: false })
    .limit(200);

  if (error) {
    throw error;
  }

  const rows = (data || []) as unknown as Array<Partial<ArticleRunRecord>>;
  return rows.map(
    row =>
      ({
        ...(row as Partial<ArticleRunRecord>),
        outline_markdown: null,
        final_markdown: null,
        publish_result: null,
      }) as ArticleRunRecord,
  );
};

export const getArticleRun = async (userId: string, runId: string): Promise<ArticleRunRecord | null> => {
  const client = assertSupabase();
  const { data, error } = await client
    .from(TABLE)
    .select('*')
    .eq('user_id', userId)
    .eq('run_id', runId)
    .maybeSingle();

  if (error) {
    throw error;
  }

  return (data as ArticleRunRecord | null) ?? null;
};

export const upsertArticleRun = async (payload: ArticleRunUpsertInput): Promise<void> => {
  const client = assertSupabase();
  const { error } = await client.from(TABLE).upsert(payload, {
    onConflict: 'user_id,run_id',
  });

  if (error) {
    throw error;
  }
};

export const deleteArticleRun = async (userId: string, runId: string): Promise<void> => {
  const client = assertSupabase();
  const { error } = await client.from(TABLE).delete().eq('user_id', userId).eq('run_id', runId);

  if (error) {
    throw error;
  }
};
