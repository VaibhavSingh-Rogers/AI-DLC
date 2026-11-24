import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { AppComponent } from './app.component';

describe('AppComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AppComponent],
      providers: [provideHttpClient()],
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it('lists only matching assigned tickets', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    app.tickets = [
      { key: 'APP-12', summary: 'Angular payment banner', description: '', repository_candidates: [] },
      { key: 'API-4', summary: 'Customer endpoint', description: '', repository_candidates: [] },
    ];
    app.ticketFilter = 'angular';
    expect(app.filteredTickets.map(ticket => ticket.key)).toEqual(['APP-12']);
  });

  it('lets users select from all accessible repos instead of Jira references', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    app.repositories = [{ full_name: 'RogersCommunications/fallback' }];
    app.selectedTicket = { repository_candidates: [
      'RogersCommunications/api', 'RogersCommunications/ui',
    ] };
    expect(app.repositoryOptions).toEqual(['RogersCommunications/fallback']);
    app.repositoryFilter = 'fallback';
    expect(app.repositoryTotalMatches).toBe(1);
    expect(app.selectedRepository).toBe('');
  });

  it('renders the workflow console', () => {
    const fixture = TestBed.createComponent(AppComponent);
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('h1')?.textContent).toContain('From jira ticket to pull request');
  });

  it('renders architecture and Copilot Markdown and live command output', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    app.apiToken = '';
    app.connected = true;
    app.run = { phase: 'running', state: { architecture: { stack: 'node', proposal: '# Architecture\n\n**Plan**' } } };
    app.chatMessages = [{ role: 'assistant', content: '## Answer\n\n```ts\nconst x = 1;\n```' }];
    app.events = [
      { id: 1, stage: 'tests', event: 'started' },
      { id: 2, stage: 'tests', event: 'progress', phase: 'running', percent: 50,
        total_commands: 2, completed_commands: 1, command: ['npm', 'test'] },
      { id: 3, stage: 'tests', event: 'output', output: 'test running\n' }
    ];
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.architecture-panel h1')?.textContent).toBe('Architecture');
    expect(element.querySelector('.chat-message h2')?.textContent).toBe('Answer');
    expect(element.querySelector('.chat-message pre code')?.textContent).toContain('const x = 1');
    expect(element.querySelector('.build-live progress')?.getAttribute('value')).toBe('50');
    expect(element.querySelector('.live-build-output')?.textContent).toContain('test running');
    app.ngOnDestroy();
  });

  it('resets progress and logs on each verification attempt and bounds the visible tail', () => {
    const app = TestBed.createComponent(AppComponent).componentInstance;
    app.events = [
      { id: 1, stage: 'tests', event: 'started' },
      { id: 2, stage: 'tests', event: 'progress', percent: 100 },
      { id: 3, stage: 'tests', event: 'output', output: 'old attempt' },
      { id: 4, stage: 'tests', event: 'started' }
    ];
    expect(app.buildProgress).toBeNull();
    expect(app.buildOutput).toBe('');
    app.events.push({ id: 5, stage: 'tests', event: 'output', output: 'x'.repeat(21000) + 'end' });
    expect(app.buildOutput.length).toBe(20000);
    expect(app.buildOutput.endsWith('end')).toBeTrue();
  });

  it('does not leave stopped commands marked as running', () => {
    const app = TestBed.createComponent(AppComponent).componentInstance;
    app.events = [{ id: 1, stage: 'tests', event: 'started' }];
    app.run = { phase: 'failed' };
    expect(app.stageStatus('tests')).toBe('failed');
    app.run.phase = 'cancelled';
    expect(app.stageStatus('tests')).toBe('cancelled');
  });

  it('calculates CI percentage from finished observed checks, not elapsed time or success', () => {
    const app = TestBed.createComponent(AppComponent).componentInstance;
    expect(app.ciPercent).toBeNull();
    app.events = [{ stage: 'quality', event: 'progress', observed_checks: 4, pending_checks: 1, failed_checks: 1 }];
    expect(app.ciPercent).toBe(75);
    app.events[0].pending_checks = 0;
    expect(app.ciPercent).toBe(100);
    app.events[0].observed_checks = 0;
    expect(app.ciPercent).toBeNull();
  });

  it('shows live CI checks and resets old progress when CI is rechecked', () => {
    const app = TestBed.createComponent(AppComponent).componentInstance;
    app.run = { phase: 'running', state: { ci_result: { checks: [{ name: 'Old build' }] } } };
    app.events = [
      { id: 1, stage: 'quality', event: 'started' },
      { id: 2, stage: 'quality', event: 'progress', observed_checks: 1, pending_checks: 0,
        checks: [{ name: 'Current build' }] }
    ];
    expect(app.ciChecks[0].name).toBe('Current build');
    app.events.push({ id: 3, stage: 'quality', event: 'started' });
    expect(app.ciChecks).toEqual([]);
    expect(app.ciPercent).toBeNull();
  });
});
