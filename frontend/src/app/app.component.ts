import { CommonModule } from '@angular/common';
import { HttpClient, HttpErrorResponse, HttpHeaders, HttpParams } from '@angular/common/http';
import { Component, OnDestroy, OnInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { firstValueFrom } from 'rxjs';
import { MarkdownPipe } from './markdown.pipe';

interface BuildProgress {
  phase: 'preparing' | 'running' | 'completed' | 'failed';
  command?: string[];
  command_index?: number;
  total_commands?: number;
  completed_commands?: number;
  percent?: number | null;
}

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [CommonModule, FormsModule, MarkdownPipe],
  templateUrl: './app.component.html',
  styleUrl: './app.component.scss'
})
export class AppComponent implements OnInit, OnDestroy {
  readonly stages = [
    { id: 'branch', label: 'Prepare local feature branch', group: 'Prepare' },
    { id: 'load_story', label: 'Jira requirements', group: 'Intake' },
    { id: 'architecture', label: 'Plan', group: 'Plan' },
    { id: 'human_approval', label: 'Plan approval', group: 'Plan' },
    { id: 'plan', label: 'Task planning', group: 'Build' },
    { id: 'develop', label: 'Implementation', group: 'Build' },
    { id: 'tests', label: 'Build and tests', group: 'Verify' },
    { id: 'code_approval', label: 'Pre-push review', group: 'Review' },
    { id: 'publish', label: 'Approved feature-branch push', group: 'Publish' },
    { id: 'quality', label: 'Existing CI and SonarQube', group: 'Verify' },
    { id: 'summary', label: 'Change summary', group: 'Complete' },
    { id: 'final_decision', label: 'Choose PR or finish', group: 'Complete' },
    { id: 'finish', label: 'Finish without merging', group: 'Complete' }
  ];
  apiUrl = sessionStorage.getItem('ai-dlc-api-url') || window.location.origin;
  apiToken = sessionStorage.getItem('ai-dlc-api-token') || '';
  connected = false;
  mockMode = false;
  connecting = false;
  connectionError = '';
  tickets: any[] = [];
  repositories: any[] = [];
  recentRuns: any[] = [];
  copilotUsage: any = null;
  private usageLoadedAt = 0;
  private usageHandle: number | null = null;
  selectedTicket: any = null;
  selectedRepository = '';
  targets: any[] = [];
  selectedTarget = '';
  selectedStack = '';
  availableStacks: any[] = [];
  availableModels: any[] = [{ id: 'auto', name: 'Auto (organization default)' }];
  selectedModel = 'auto';
  sonarMode: 'auto' | 'required' | 'off' = 'auto';
  maxChangedFiles = 10;
  allowedPathsText = '';
  steerBusy = false;
  recheckBusy = false;
  targetError = '';
  repositoryNotApproved = false;
  workflowReady = false;
  setupBlockers: string[] = [];
  checkingTarget = false;
  repositoryDefaultBranch = '';
  branches: any[] = [];
  branchName = '';
  baseBranch = '';
  branchCollisionNotice = '';
  checkingBranch = false;
  branchError = '';
  ticketFilter = '';
  repositoryFilter = '';
  repositoryDropdownOpen = false;
  ticketLoading = false;
  startLoading = false;
  requestError = '';
  run: any = null;
  events: any[] = [];
  diff: any = { files: [], diff: '', updated_at: '' };
  selectedDiffFile = '';
  chatMessages: any[] = [];
  chatText = '';
  chatBusy = false;
  revisionBusy = false;
  approvalComment = '';
  approver = sessionStorage.getItem('ai-dlc-approver') || '';
  ticketRailCollapsed = sessionStorage.getItem('ai-dlc-rail-collapsed') === '1';
  ticketsCollapsed = sessionStorage.getItem('ai-dlc-tickets-collapsed') === '1';
  runsCollapsed = sessionStorage.getItem('ai-dlc-runs-collapsed') === '1';
  approvalLoading = false;
  finalAction: 'skip_pr' | 'create_pr' = 'skip_pr';
  finalTargetBranch = '';
  finalTargetBranches: any[] = [];
  finalBranchesLoading = false;
  finalBranchesError = '';
  private finalBranchRunId = ''; 
  cancelLoading = false;
  lastUpdated = '';
  private pollHandle: number | null = null;
  private polling = false;

  constructor(private readonly http: HttpClient) {}

  ngOnInit(): void {
    const issue = new URLSearchParams(window.location.search).get('issue');
    if (this.apiToken) void this.connect(issue || undefined);
  }

  ngOnDestroy(): void { this.stopPolling(); this.stopUsagePolling(); }

  get filteredTickets(): any[] {
    const query = this.ticketFilter.trim().toLowerCase();
    return query ? this.tickets.filter(ticket => `${ticket.key} ${ticket.summary} ${ticket.description}`.toLowerCase().includes(query)) : this.tickets;
  }

  get repositoryOptions(): string[] {
    const query = this.repositoryFilter.trim().toLowerCase();
    const options: string[] = this.repositories.map(repository => repository.full_name);
    const matches = query ? options.filter(name => name.toLowerCase().includes(query)) : options;
    const suggested = new Set<string>((this.selectedTicket?.repository_candidates || []).map((name: string) => name.toLowerCase()));
    const ordered = matches.sort((a, b) => Number(suggested.has(b.toLowerCase())) - Number(suggested.has(a.toLowerCase())) || a.localeCompare(b));
    const limited = ordered.slice(0, 150);
    if (this.selectedRepository && !limited.includes(this.selectedRepository)) limited.unshift(this.selectedRepository);
    return limited;
  }

  get repositoryTotalMatches(): number {
    const query = this.repositoryFilter.trim().toLowerCase();
    return this.repositories.filter(repo => repo.full_name.toLowerCase().includes(query)).length;
  }

  repositoryStatus(name: string): string {
    const repository = this.repositories.find(item => item.full_name === name);
    if (!repository) return 'not listed';
    return repository.permissions?.push === false ? 'read only' : 'accessible';
  }

  get selectedProfile(): string { return this.selectedStack || this.targets.find(target => target.name === this.selectedTarget)?.stack || ''; }

  get currentApprovalLabel(): string {
    return ({ architecture_approval: 'Approve plan', code_approval: 'Approve code for push', completion_decision: 'Final delivery: optional pull request' } as Record<string, string>)[this.run?.pending_approval?.type || ''] || 'Review workflow';
  }

  get currentFileDiff(): string {
    if (!this.selectedDiffFile) return this.diff.diff;
    return this.diff.diff.split(/(?=^diff --git )/m).find((section: string) => section.includes(` b/${this.selectedDiffFile}\n`)) || '';
  }

  get diffLines(): any[] {
    return this.currentFileDiff.split('\n').map((text: string) => ({ text, kind: text.startsWith('+') && !text.startsWith('+++') ? 'added' : text.startsWith('-') && !text.startsWith('---') ? 'removed' : text.startsWith('@@') ? 'hunk' : '' }));
  }

  get latestCiEvent(): any {
    const start = this.events.map(event => event.stage === 'quality' && event.event === 'started').lastIndexOf(true);
    return this.events.slice(Math.max(0, start)).reverse()
      .find((event: any) => event.stage === 'quality' && event.event === 'progress') || null;
  }

  get ciChecks(): any[] {
    return this.stageStatus('quality') === 'running' ? this.latestCiEvent?.checks || [] : this.run?.state?.ci_result?.checks || [];
  }

  private get currentBuildEvents(): any[] {
    const start = this.events.map(event => event.stage === 'tests' && event.event === 'started').lastIndexOf(true);
    return this.events.slice(Math.max(0, start)).filter(event => event.stage === 'tests');
  }

  get buildProgress(): BuildProgress | null {
    return [...this.currentBuildEvents].reverse().find(event => event.event === 'progress') || null;
  }

  get buildOutput(): string {
    return this.currentBuildEvents.filter(event => event.event === 'output')
      .map(event => event.output || '').join('').slice(-20000);
  }

  get ciPercent(): number | null {
    const progress = this.latestCiEvent;
    if (!progress || !Number.isFinite(progress.observed_checks) || progress.observed_checks <= 0 ||
        !Number.isFinite(progress.pending_checks)) return null;
    return Math.min(100, Math.floor(100 * Math.max(0, progress.observed_checks - progress.pending_checks) / progress.observed_checks));
  }

  get completedStageCount(): number { return this.stages.filter(stage => ['complete', 'waiting'].includes(this.stageStatus(stage.id))).length; }

  async connect(issueKey?: string): Promise<void> {
    this.connectionError = '';
    if (!this.apiToken.trim()) { this.connectionError = 'Enter the local API bearer token to connect.'; return; }
    this.connecting = true;
    this.apiUrl = this.apiUrl.trim().replace(/\/$/, '');
    try {
      const health = await firstValueFrom(this.http.get<any>(this.url('/health'), { headers: this.headers() }));
      this.mockMode = !!health.mock_mode;
      this.connected = true;
      sessionStorage.setItem('ai-dlc-api-url', this.apiUrl);
      sessionStorage.setItem('ai-dlc-api-token', this.apiToken);
      const [, repositories, stackResult] = await Promise.all([
        this.loadTickets(),
        firstValueFrom(this.http.get<any>(this.url('/api/repositories'), { headers: this.headers() })),
        firstValueFrom(this.http.get<any>(this.url('/api/stacks'), { headers: this.headers() }))
      ]);
      this.availableStacks = stackResult.stacks || [];
      try {
        const modelResult = await firstValueFrom(this.http.get<any>(this.url('/api/copilot/models'), { headers: this.headers() }));
        this.availableModels = modelResult.models || this.availableModels;
      } catch { /* Auto model still works if SDK model listing is blocked */ }
      this.repositories = repositories.repositories || [];
      await this.loadRuns();
      void this.loadCopilotUsage();
      if (this.usageHandle === null) this.usageHandle = window.setInterval(() => void this.loadCopilotUsage(), 60000);
      if (issueKey) this.selectTicket(this.tickets.find(ticket => ticket.key.toLowerCase() === issueKey.toLowerCase()) || null);
    } catch (error) { this.connected = false; this.connectionError = this.errorMessage(error); }
    finally { this.connecting = false; }
  }

  async loadRuns(): Promise<void> {
    try {
      const data = await firstValueFrom(this.http.get<any>(this.url('/api/workflows'), { headers: this.headers() }));
      this.recentRuns = data.runs || [];
    } catch (error) { this.requestError = this.errorMessage(error); }
  }

  async loadCopilotUsage(): Promise<void> {
    this.usageLoadedAt = Date.now();
    try {
      this.copilotUsage = await firstValueFrom(this.http.get<any>(this.url('/api/copilot/usage'), { headers: this.headers() }));
    } catch { /* usage is informational; the console works without it */ }
  }

  get premiumQuota(): any { return this.copilotUsage?.quota?.premium_interactions || null; }

  usageAgents(usage: any): any[] {
    return Object.entries(usage?.by_agent || {}).map(([name, value]: [string, any]) => ({ name, ...value }));
  }

  usageModels(usage: any): any[] {
    return Object.entries(usage?.by_model || {}).map(([name, value]: [string, any]) => ({ name, ...value }));
  }

  async openRun(runId: string): Promise<void> {
    this.requestError = '';
    try {
      this.run = await firstValueFrom(this.http.get<any>(this.url(`/api/workflows/${runId}`), { headers: this.headers() }));
      this.events = [];
      this.chatMessages = [];
      this.diff = { files: [], diff: '', updated_at: '' };
      this.finalBranchRunId = '';
      this.startPolling();
      await this.refreshRun();
    } catch (error) { this.requestError = this.errorMessage(error); }
  }

  async loadTickets(): Promise<void> {
    this.ticketLoading = true;
    try {
      const collected: any[] = [];
      let cursor: string | null = null;
      let startAt = 0;
      const seenPages = new Set<string>();
      do {
        let params = new HttpParams().set('page_size', '100').set('start_at', String(startAt));
        if (cursor) params = params.set('cursor', cursor);
        const page = await firstValueFrom(this.http.get<any>(this.url('/api/jira/my-issues'), { headers: this.headers(), params }));
        collected.push(...(page.issues || []));
        const next = page.next_page;
        if (next == null) break;
        const key = String(next);
        if (seenPages.has(key)) throw new Error('Jira returned a repeated pagination cursor');
        seenPages.add(key);
        cursor = typeof next === 'string' ? next : null;
        startAt = typeof next === 'number' ? next : 0;
      } while (true);
      this.tickets = collected;
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.ticketLoading = false; }
  }

  selectTicket(ticket: any): void {
    this.selectedTicket = ticket;
    const suggested = ticket?.repository_candidates?.length === 1 ? ticket.repository_candidates[0] : '';
    this.selectedRepository = this.repositories.some(repo => repo.full_name.toLowerCase() === suggested.toLowerCase()) ? suggested : '';
    this.repositoryFilter = '';
    this.targets = [];
    this.selectedTarget = '';
    this.selectedStack = '';
    this.targetError = '';
    this.repositoryNotApproved = false;
    this.workflowReady = false;
    this.setupBlockers = [];
    this.repositoryDefaultBranch = '';
    this.branches = [];
    this.baseBranch = '';
    this.branchCollisionNotice = '';
    this.branchError = '';
    this.branchName = ticket ? `feature/${ticket.key}` : '';
    this.requestError = '';
    if (this.selectedRepository) this.loadRepository();
  }

  loadRepository(): void {
    this.selectedStack = '';
    this.branchCollisionNotice = '';
    this.branchError = '';
    void this.loadTargets();
    void this.loadBranches();
  }

  async loadTargets(): Promise<void> {
    if (!this.selectedRepository) return;
    this.targetError = '';
    this.repositoryNotApproved = false;
    this.workflowReady = false;
    this.setupBlockers = [];
    this.targets = [];
    this.selectedTarget = '';
    const [owner, name] = this.selectedRepository.split('/');
    if (!owner || !name) return;
    this.checkingTarget = true;
    try {
      const result = await firstValueFrom(this.http.get<any>(this.url(`/api/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/targets`), { headers: this.headers() }));
      this.repositoryDefaultBranch = result.default_branch || '';
      if (!result.approved) { this.repositoryNotApproved = true; this.setupBlockers = result.setup_blockers || []; return; }
      this.targets = result.targets || [];
      this.workflowReady = result.workflow_ready === true;
      this.setupBlockers = result.setup_blockers || [];
      if (this.targets.length === 1) this.selectedTarget = this.targets[0].name;
    } catch (error) { this.targetError = this.errorMessage(error); }
    finally { this.checkingTarget = false; }
  }

  async loadBranches(): Promise<void> {
    if (!this.selectedRepository) return;
    const [owner, name] = this.selectedRepository.split('/');
    if (!owner || !name) return;
    try {
      const result = await firstValueFrom(this.http.get<any>(this.url(`/api/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/branches`), { headers: this.headers() }));
      this.branches = result.branches || [];
      this.baseBranch = result.default_branch || this.branches[0]?.name || '';
      await this.checkBranch();
    } catch (error) { this.branchError = this.errorMessage(error); }
  }

  async checkBranch(): Promise<void> {
    this.branchError = '';
    if (!this.selectedRepository || !this.branchName.trim() || !this.baseBranch) return;
    const [owner, name] = this.selectedRepository.split('/');
    if (!owner || !name) return;
    this.checkingBranch = true;
    try {
      const requested = this.branchName.trim();
      let candidate = requested;
      let collisionCount = 0;
      for (let attempt = 0; attempt < 10; attempt++) {
        const result = await firstValueFrom(this.http.get<any>(this.url(`/api/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/branch-check`), {
          headers: this.headers(), params: new HttpParams().set('branch', candidate).set('base_branch', this.baseBranch),
        }));
        if (result.branch_name === candidate) {
          this.branchName = candidate;
          if (collisionCount) this.branchCollisionNotice = `${requested} already exists; selected ${candidate}.`;
          return;
        }
        if (!result.branch_name || result.branch_name === candidate) break;
        candidate = result.branch_name;
        collisionCount++;
      }
      this.branchError = 'Could not find an unused branch name. Enter another name and try again.';
    } catch (error) { this.branchError = this.errorMessage(error); }
    finally { this.checkingBranch = false; }
  }

  changeBranchName(value: string): void {
    this.branchName = value;
    this.branchCollisionNotice = '';
    this.branchError = '';
  }

  chooseDifferentBranch(): void {
    this.branchName = '';
    this.branchCollisionNotice = '';
    this.branchError = '';
  }

  changeBaseBranch(value: string): void {
    this.baseBranch = value;
    this.branchCollisionNotice = '';
    void this.checkBranch();
  }

  async startWorkflow(): Promise<void> {
    if (!this.selectedTicket || !this.selectedRepository || !this.selectedTarget || !this.workflowReady || !this.branchName.trim() || !this.baseBranch || this.startLoading) return;
    this.startLoading = true;
    this.requestError = '';
    try {
      const body = { jira_key: this.selectedTicket.key, repository: this.selectedRepository, target: this.selectedTarget,
        branch_name: this.branchName.trim(), base_branch: this.baseBranch,
        model: this.selectedModel, sonar_mode: this.sonarMode,
        max_changed_files: this.maxChangedFiles,
        allowed_paths: this.allowedPathsText.split(',').map(p => p.trim()).filter(Boolean),
        ...(this.selectedProfile ? { stack: this.selectedProfile } : {}) };
      this.run = await firstValueFrom(this.http.post<any>(this.url('/api/workflows'), body, { headers: this.headers() }));
      this.branchName = this.run.state.branch;
      this.events = [];
      this.chatMessages = [];
      this.diff = { files: [], diff: '', updated_at: '' };
      this.selectedDiffFile = '';
      this.approvalComment = '';
      this.finalBranchRunId = '';
      this.startPolling();
      await this.refreshRun();
      await this.loadRuns();
    } catch (error: any) {
      if (error?.status === 409 && this.selectedRepository) {
        await this.checkBranch();
        if (this.branchCollisionNotice) { this.requestError = ''; return; }
      }
      this.requestError = this.errorMessage(error);
    }
    finally { this.startLoading = false; }
  }

  async cancelRun(): Promise<void> {
    if (!this.run || this.cancelLoading || !['running', 'awaiting_approval'].includes(this.run.phase)) return;
    if (!window.confirm('Cancel this workflow? Already published commits or PRs will remain on GitHub.')) return;
    this.cancelLoading = true;
    try {
      this.run = await firstValueFrom(this.http.post<any>(this.url(`/api/workflows/${this.run.run_id}/cancel`), {}, { headers: this.headers() }));
      this.stopPolling();
      await this.refreshRun();
      await this.loadRuns();
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.cancelLoading = false; }
  }

  async loadFinalBranches(): Promise<void> {
    if (!this.run || this.finalBranchesLoading || this.finalBranchRunId === this.run.run_id) return;
    const runId = this.run.run_id;
    const [owner, name] = (this.run.state.repository || '').split('/');
    if (!owner || !name) return;
    this.finalBranchesLoading = true;
    this.finalBranchesError = '';
    try {
      const response = await firstValueFrom(this.http.get<any>(
        this.url(`/api/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/branches`),
        { headers: this.headers() }));
      if (this.run?.run_id !== runId) return;
      this.finalTargetBranches = (response.branches || [])
        .filter((branch: any) => branch.name && branch.name !== this.run.state.branch)
        .sort((a: any, b: any) => Number(b.name.startsWith('release/')) - Number(a.name.startsWith('release/')) || a.name.localeCompare(b.name));
      this.finalTargetBranch = '';
      this.finalBranchRunId = runId;
    } catch (error) {
      this.finalBranchesError = this.errorMessage(error);
    } finally { this.finalBranchesLoading = false; }
  }

  get copilotActivity(): any[] {
    return this.events.filter(e => e.stage === 'copilot' &&
      (e.event === 'agent_reply' || e.event === 'agent_activity' || e.event === 'steered')).slice(-18);
  }

  get canSteer(): boolean { return this.run?.phase === 'running' && !!this.run?.agent_busy; }

  async steerAgent(): Promise<void> {
    const message = this.chatText.trim();
    if (!message || !this.canSteer || this.steerBusy) return;
    this.steerBusy = true;
    this.requestError = '';
    try {
      await firstValueFrom(this.http.post(this.url(`/api/workflows/${this.run.run_id}/steer`), { message }, { headers: this.headers() }));
      this.chatText = '';
      await this.refreshChat();
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.steerBusy = false; }
  }

  async recheckQuality(): Promise<void> {
    if (!this.run || this.recheckBusy || this.run.phase !== 'failed') return;
    this.recheckBusy = true;
    this.requestError = '';
    try {
      await firstValueFrom(this.http.post(this.url(`/api/workflows/${this.run.run_id}/recheck-quality`), {}, { headers: this.headers() }));
      this.startPolling();
      await this.refreshRun();
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.recheckBusy = false; }
  }

  get canChat(): boolean {
    return !!this.run && ['awaiting_approval', 'completed', 'failed', 'rejected'].includes(this.run.phase);
  }

  async refreshChat(): Promise<void> {
    if (!this.run) return;
    try {
      const response = await firstValueFrom(this.http.get<any>(this.url(`/api/workflows/${this.run.run_id}/chat`), { headers: this.headers() }));
      this.chatMessages = response.messages || [];
    } catch { /* main workflow polling remains active if chat history cannot load */ }
  }

  async sendChat(): Promise<void> {
    const message = this.chatText.trim();
    if (!message || !this.canChat || this.chatBusy) return;
    this.chatBusy = true;
    this.requestError = '';
    try {
      await firstValueFrom(this.http.post(this.url(`/api/workflows/${this.run.run_id}/chat`), { message }, { headers: this.headers() }));
      this.chatText = '';
      await this.refreshChat();
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.chatBusy = false; }
  }

  async requestRevision(): Promise<void> {
    if (!this.run?.pending_approval || this.revisionBusy || !this.approvalComment.trim()) return;
    if (!['architecture_approval', 'code_approval'].includes(this.run.pending_approval.type)) return;
    this.revisionBusy = true;
    this.requestError = '';
    try {
      await firstValueFrom(this.http.post(this.url(`/api/workflows/${this.run.run_id}/approval`), {
        approved: false, approval_type: this.run.pending_approval.type,
        action: 'revise', comment: this.approvalComment.trim(),
        approver: this.approver.trim() || 'Reviewer'
      }, { headers: this.headers() }));
      this.approvalComment = '';
      await this.refreshRun();
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.revisionBusy = false; }
  }

  async decide(approved: boolean): Promise<void> {
    if (!this.run?.pending_approval || this.approvalLoading) return;
    if (approved && this.run.pending_approval.type === 'completion_decision' &&
        this.finalAction === 'create_pr' && !this.finalTargetBranch) {
      this.requestError = 'Select a PR destination branch, or choose Finish without PR.';
      return;
    }
    this.approvalLoading = true;
    this.requestError = '';
    try {
      await firstValueFrom(this.http.post(this.url(`/api/workflows/${this.run.run_id}/approval`), {
        approved, approval_type: this.run.pending_approval.type, comment: this.approvalComment, approver: this.approver.trim() || 'Reviewer',
        change_digest: this.run.pending_approval.change_digest || null,
        ...(approved && this.run.pending_approval.type === 'completion_decision' ?
          { action: this.finalAction, target_branch: this.finalAction === 'create_pr' ? this.finalTargetBranch : null } : {})
      }, { headers: this.headers() }));
      sessionStorage.setItem('ai-dlc-approver', this.approver.trim() || 'Reviewer');
      this.approvalComment = '';
      await this.refreshRun();
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.approvalLoading = false; }
  }

  async refreshRun(): Promise<void> {
    if (!this.run || this.polling) return;
    this.polling = true;
    try {
      const [run, eventResponse, diff] = await Promise.all([
        firstValueFrom(this.http.get<any>(this.url(`/api/workflows/${this.run.run_id}`), { headers: this.headers() })),
        firstValueFrom(this.http.get<any>(this.url(`/api/workflows/${this.run.run_id}/events`), { headers: this.headers(), params: new HttpParams().set('after', String(this.events.at(-1)?.id || 0)) })),
        firstValueFrom(this.http.get<any>(this.url(`/api/workflows/${this.run.run_id}/diff`), { headers: this.headers() }))
      ]);
      this.run = run;
      // Chat is checkpoint-gated; do not send messages while the editing agent works.
      if (['awaiting_approval', 'completed', 'failed', 'rejected'].includes(run.phase)) {
        await this.refreshChat();
      }
      if (run.pending_approval?.type === 'completion_decision' && this.finalBranchRunId !== run.run_id) {
        void this.loadFinalBranches();
      }
      this.events = [...this.events, ...(eventResponse.events || [])];
      let remainingOutput = 20000;
      for (let index = this.events.length - 1; index >= 0; index--) {
        const event = this.events[index];
        if (event.stage !== 'tests' || event.event !== 'output') continue;
        const output: string = event.output || '';
        event.output = remainingOutput > 0 ? output.slice(-remainingOutput) : '';
        remainingOutput = Math.max(0, remainingOutput - output.length);
      }
      this.diff = diff;
      if (!this.selectedDiffFile || !diff.files.includes(this.selectedDiffFile)) this.selectedDiffFile = diff.files[0] || '';
      this.lastUpdated = new Date().toLocaleTimeString();
      // Account quota needs a Copilot CLI round-trip, so refresh it less often than the run.
      if (Date.now() - this.usageLoadedAt > 30000) void this.loadCopilotUsage();
      if (['completed', 'failed', 'rejected', 'cancelled'].includes(run.phase)) {
        this.stopPolling();
        void this.loadCopilotUsage();
        void this.loadRuns();
      }
    } catch (error) { this.requestError = this.errorMessage(error); }
    finally { this.polling = false; }
  }

  stageStatus(stageId: string): string {
    const approvalStage: Record<string, string> = { architecture_approval: 'human_approval', code_approval: 'code_approval', completion_decision: 'final_decision' };
    if (approvalStage[this.run?.pending_approval?.type || ''] === stageId) return 'waiting';
    if (!this.run) return 'queued';
    const records = this.events.filter((event: any) => event.stage === stageId);
    const started = [...records].reverse().find((event: any) => event.event === 'started');
    const completed = [...records].reverse().find((event: any) => event.event === 'completed');
    if (started && (!completed || started.id > completed.id)) {
      return this.run.phase === 'failed' ? 'failed' : this.run.phase === 'cancelled' ? 'cancelled' : 'running';
    }
    if (completed) return ['failed', 'tests_failed', 'quality_failed'].includes(completed.status) ? 'failed' : 'complete';
    if (this.run.phase === 'failed' && stageId === 'quality' && this.run.state.quality_result?.passed === false) return 'failed';
    return 'queued';
  }

  stageTime(stageId: string): string {
    const event = [...this.events].reverse().find((item: any) => item.stage === stageId);
    return event ? new Date(event.time).toLocaleTimeString() : '';
  }

  statusLabel(status: string): string {
    return ({ running: 'In progress', waiting: 'Review needed', complete: 'Complete', failed: 'Failed', cancelled: 'Cancelled', queued: 'Queued' } as Record<string, string>)[status] || status;
  }

  showWorkflow(): void { this.run = null; this.events = []; this.chatMessages = []; this.diff = { files: [], diff: '', updated_at: '' }; this.stopPolling(); }
  toggleTicketRail(): void { this.ticketRailCollapsed = !this.ticketRailCollapsed; sessionStorage.setItem('ai-dlc-rail-collapsed', this.ticketRailCollapsed ? '1' : '0'); }
  toggleTickets(): void { this.ticketsCollapsed = !this.ticketsCollapsed; sessionStorage.setItem('ai-dlc-tickets-collapsed', this.ticketsCollapsed ? '1' : '0'); }
  toggleRuns(): void { this.runsCollapsed = !this.runsCollapsed; sessionStorage.setItem('ai-dlc-runs-collapsed', this.runsCollapsed ? '1' : '0'); }
  clearSession(): void { this.stopPolling(); this.stopUsagePolling(); this.copilotUsage = null; sessionStorage.removeItem('ai-dlc-api-token'); this.apiToken = ''; this.connected = false; this.tickets = []; this.repositories = []; this.run = null; this.chatMessages = []; }
  openPullRequest(): void { if (this.run?.state.pr_url) window.open(this.run.state.pr_url, '_blank', 'noopener,noreferrer'); }
  isApproval(type: string): boolean { return this.run?.pending_approval?.type === type; }
  private startPolling(): void { this.stopPolling(); this.pollHandle = window.setInterval(() => void this.refreshRun(), 1600); }
  private stopPolling(): void { if (this.pollHandle !== null) window.clearInterval(this.pollHandle); this.pollHandle = null; }
  private stopUsagePolling(): void { if (this.usageHandle !== null) window.clearInterval(this.usageHandle); this.usageHandle = null; }
  private url(path: string): string { return `${this.apiUrl.replace(/\/$/, '')}${path}`; }
  private headers(): HttpHeaders { return new HttpHeaders({ Authorization: `Bearer ${this.apiToken}` }); }
  private errorMessage(error: any): string {
    const detail = error?.error?.detail;
    if (detail?.repository_candidates) return `The ticket mentions multiple repositories: ${detail.repository_candidates.join(', ')}. Select the intended repository before starting.`;
    return typeof detail === 'string' ? detail : detail?.message || error?.message || `Request failed (${error?.status || 'network'}).`;
  }
}
