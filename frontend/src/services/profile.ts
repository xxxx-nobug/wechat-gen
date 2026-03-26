import { supabase } from '../lib/supabase';
import type { UserProfile, UserProfileUpsertInput } from '../types/profile';

const TABLE = 'user_profiles';

const assertSupabase = () => {
  if (!supabase) {
    throw new Error('Supabase 未配置，请先设置 VITE_SUPABASE_URL 和 VITE_SUPABASE_ANON_KEY');
  }
  return supabase;
};

export const getUserProfile = async (userId: string): Promise<UserProfile | null> => {
  const client = assertSupabase();
  const { data, error } = await client.from(TABLE).select('*').eq('id', userId).maybeSingle();
  if (error) {
    throw error;
  }
  return (data as UserProfile | null) ?? null;
};

export const upsertUserProfile = async (payload: UserProfileUpsertInput): Promise<void> => {
  const client = assertSupabase();
  const { error } = await client.from(TABLE).upsert(payload, { onConflict: 'id' });
  if (error) {
    throw error;
  }
};
