import { Pipe, PipeTransform } from '@angular/core';
import { Marked } from 'marked';

const markdown = new Marked({
  gfm: true,
  breaks: true,
  renderer: {
    html: ({ text }) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  }
});

@Pipe({ name: 'markdown', standalone: true })
export class MarkdownPipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    // Keep Angular's innerHTML sanitization; never trust agent-generated HTML.
    return markdown.parse(value || '', { async: false });
  }
}
