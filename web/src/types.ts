export type Language = 'auto' | 'en' | 'hi' | 'hinglish';
export type Script = 'auto' | 'devanagari' | 'roman';
export type Quality = 'quick' | 'better' | 'best';
export type Urgency = 'now' | 'hour' | 'day';
export type Status =
  | 'queued' | 'preparing' | 'transcribing' | 'waiting_for_gpu' | 'done' | 'failed' | 'cancelled';

export interface Choices {
  urgency: Urgency;
  quality: Quality;
  language: Language;
  script: Script;
}

export interface Segment { start: number; end: number; text: string }

export interface Transcript extends Choices {
  id: string;
  status: Status;
  engine: string;
  actual_engine: string | null;
  detected_language: string | null;
  requested_script?: Script;
  due_at: string | null;
  estimated_ready_at: string | null;
  queue_position: number | null;
  is_preview: boolean;
  translate: boolean;
  model_id: string | null;
  text: string;
  edited_text: string | null;
  translation: string | null;
  segments: Segment[];
  error: string | null;
  fallback_reason: string | null;
  chunks_done: number;
  chunks_total: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Note {
  id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  duration_seconds: number | null;
  created_at: string;
  updated_at: string;
  status: Status;
  shown_transcript_id: string | null;
  transcripts: Transcript[];
}

export interface Settings extends Choices {
  translate: boolean;
  preview: boolean;
  engines: string[];
  max_bytes: number;
  max_seconds: number;
}

export interface Queue {
  items: {
    note_id: string; transcript_id: string; queue_position?: number | null; estimated_ready_at?: string | null;
  }[];
  gpu: { enabled: boolean; active: boolean; next_start_at: string | null; hours_left_today: number | null };
  worker_seen_at: string | null;
  lanes_seen_at?: { local: string | null; kaggle: string | null };
}

export interface UploadResult {
  filename: string;
  duplicate: boolean;
  note: Note | null;
  error: string | null;
}
