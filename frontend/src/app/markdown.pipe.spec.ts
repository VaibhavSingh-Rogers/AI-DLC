import { DomSanitizer } from '@angular/platform-browser';
import { SecurityContext } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MarkdownPipe } from './markdown.pipe';

describe('MarkdownPipe', () => {
  const pipe = new MarkdownPipe();

  it('renders headings, emphasis, lists, tables, links and fenced code', () => {
    const html = pipe.transform('# Plan\n\n**Important**\n\n- Build\n- Test\n\n' +
      '| Stage | Status |\n| --- | --- |\n| Build | Ready |\n\n' +
      '[Docs](https://example.com)\n\n```typescript\nconst value = "<tag>";\n```');
    expect(html).toContain('<h1>Plan</h1>');
    expect(html).toContain('<strong>Important</strong>');
    expect(html).toContain('<li>Build</li>');
    expect(html).toContain('<table>');
    expect(html).toContain('href="https://example.com"');
    expect(html).toContain('<pre><code class="language-typescript">');
    expect(html).toContain('&lt;tag&gt;');
  });

  it('displays raw HTML as text rather than executing it', () => {
    const html = pipe.transform('<script>alert(1)</script>\n\n<img src=x onerror="alert(1)">');
    expect(html).not.toContain('<script>');
    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;script&gt;');
  });

  it('leaves dangerous Markdown links subject to Angular sanitization', () => {
    const sanitizer = TestBed.inject(DomSanitizer);
    const html = sanitizer.sanitize(SecurityContext.HTML, pipe.transform('[bad](javascript:alert%281%29)'));
    expect(html).toContain('unsafe:javascript:');
  });

  it('accepts absent and incomplete streaming content', () => {
    expect(pipe.transform(null)).toBe('');
    expect(pipe.transform(undefined)).toBe('');
    expect(pipe.transform('```python\nprint("running")')).toContain('<pre><code');
  });
});
