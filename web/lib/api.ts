export const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';

export type Verdict = 'APPROVE' | 'APPROVE_WITH_NOTE' | 'HOLD' | 'REJECT';
export type Stage = 'ingest' | 'extract' | 'match' | 'checks' | 'investigate' | 'decide' | 'resolve';
export type Event = { run_id: string; seq: number; stage: Stage; type: string; payload: any };
export type Sample = { id: string; label: string; description: string; pdf_url?: string };
export type PurchaseOrder = { po_number: string; vendor_id?: string; vendor_name?: string; vendor_gstin?: string; issue_date?: string; required_by?: string; status?: string; currency?: string; verification_status?: string; lines?: any[]; ledger?: any[]; vendor?: any };
export type Vendor = { id: string; name: string; gstin: string; state_code?: string; bank_account_last4?: string | null; bank_account_present: boolean; bank_ifsc?: string | null; approved: boolean | null };
export type VendorInput = { name: string; gstin: string; approved: boolean | null; bank_account_number?: string; bank_ifsc?: string | null; clear_bank_account?: boolean };
export type Run = { id: string; sample_id: string; status: string; invoice: any; extraction?: any; extraction_source?: string; error?: string; checks: any[]; evidence?: any[]; conclusion?: any; decision?: any; action?: any; po?: any; ledger?: any[]; events?: Event[] };

export const verdictLabel = (v?: string) => ({ APPROVE: 'Approve', APPROVE_WITH_NOTE: 'Approve with note', HOLD: 'Hold for review', REJECT: 'Return to vendor' } as Record<string, string>)[v || ''] || 'Running';
export const verdictTone = (v?: string) => v === 'APPROVE' || v === 'APPROVE_WITH_NOTE' ? 'approved' : v === 'REJECT' ? 'rejected' : 'hold';
export const money = (n: number | undefined) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(n || 0);
export const humanRoot = (root?: string) => (root || '—').replaceAll('_', ' ').toLowerCase().replace(/(^| )\w/g, x => x.toUpperCase());

export function apiErrorMessage(error: unknown) {
  if (error instanceof Error && error.message.includes('Failed to fetch')) {
    return `Cannot reach the ResolveAI API at ${API}. Start the backend at http://127.0.0.1:8000 and try again.`;
  }
  return error instanceof Error ? error.message : 'The request could not be completed.';
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API}${path}`, init);
  } catch (error) {
    throw new Error(apiErrorMessage(error));
  }
  if (!response.ok) throw new Error(await response.text() || `Request failed: ${response.status}`);
  return response.json();
}
export const getSamples = () => request<Sample[]>('/api/samples');
export const getRuns = () => request<Run[]>('/api/runs');
export const getRun = (id: string) => request<Run>(`/api/runs/${id}`);
export const getStats = () => request<any>('/api/stats');
export const createSampleRun = (sample_id: string) => request<{ run_id: string }>(`/api/runs?sample_id=${encodeURIComponent(sample_id)}`, { method: 'POST' });
export const uploadRun = (file: File, poReference?: string) => { const body = new FormData(); body.append('file', file); if (poReference) body.append('po_reference', poReference); return request<{ run_id: string }>('/api/runs', { method: 'POST', body }); };
export const getPurchaseOrders = (query = '') => request<PurchaseOrder[]>(`/api/purchase-orders${query ? `?q=${encodeURIComponent(query)}` : ''}`);
export const getVendors = (query = '') => request<Vendor[]>(`/api/vendors${query ? `?q=${encodeURIComponent(query)}` : ''}`);
export const createVendor = (vendor: VendorInput) => request<Vendor>('/api/vendors', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(vendor) });
export const updateVendor = (id: string, vendor: VendorInput) => request<Vendor>(`/api/vendors/${encodeURIComponent(id)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(vendor) });
export const extractPurchaseOrder = (file: File) => { const body = new FormData(); body.append('file', file); return request<any>('/api/purchase-orders/extract', { method: 'POST', body }); };
export const savePurchaseOrder = (draft: any, documentToken?: string, documentHash?: string) => request<any>('/api/purchase-orders', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ draft, document_token: documentToken, document_hash: documentHash }) });
export const retryRun = (id: string) => request<{ run_id: string }>(`/api/runs/${id}/retry`, { method: 'POST' });
export const counterfactual = (id: string, payload: any) => request<any>(`/api/runs/${id}/counterfactual`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
