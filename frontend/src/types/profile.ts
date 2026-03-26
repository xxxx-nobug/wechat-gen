export interface UserProfile {
  id: string;
  email: string;
  display_name: string | null;
  avatar_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface UserProfileUpsertInput {
  id: string;
  email: string;
  display_name?: string | null;
  avatar_url?: string | null;
}
