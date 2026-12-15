import { render, screen } from '@testing-library/react';
import InterventionMediaItem, { MediaOpenLink } from '@/components/common/InterventionMediaItem';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
jest.mock(
  'react-player',
  () =>
    function ReactPlayer(props: { url: string }) {
      return <div data-testid="video-player" data-url={props.url} />;
    }
);
jest.mock(
  'react-audio-player',
  () =>
    function ReactAudioPlayer() {
      return <div data-testid="audio-player" />;
    }
);

const linkHref = (text: string) => screen.getByText(text).closest('a')?.getAttribute('href');

describe('InterventionMediaItem', () => {
  it('renders a player with an open link for video', () => {
    render(
      <InterventionMediaItem
        m={{ kind: 'external', media_type: 'video', url: 'https://example.com/v.mp4' }}
        label="Warm-up"
      />
    );
    expect(screen.getByTestId('video-player')).toHaveAttribute(
      'data-url',
      'https://example.com/v.mp4'
    );
    expect(linkHref('Open link')).toBe('https://example.com/v.mp4');
  });

  it('renders a pdf preview with an Open PDF link', () => {
    render(
      <InterventionMediaItem
        m={{ kind: 'file', media_type: 'pdf', file_url: 'https://example.com/doc.pdf' }}
        label="Sheet"
      />
    );
    expect(screen.getByTitle('Sheet').tagName).toBe('IFRAME');
    expect(linkHref('Open PDF')).toBe('https://example.com/doc.pdf');
  });

  it('renders an image with an open link', () => {
    render(
      <InterventionMediaItem
        m={{ kind: 'external', media_type: 'image', url: 'https://example.com/a.png' }}
        label="Position"
      />
    );
    expect(screen.getByRole('img', { name: 'Position' })).toHaveAttribute(
      'src',
      'https://example.com/a.png'
    );
    expect(linkHref('Open link')).toBe('https://example.com/a.png');
  });

  it('caps the image height by default and fills the width with fullWidthImage', () => {
    const m = {
      kind: 'external' as const,
      media_type: 'image' as const,
      url: 'https://example.com/a.png',
    };
    const { rerender } = render(<InterventionMediaItem m={m} label="Position" />);
    expect(screen.getByRole('img')).toHaveClass('max-h-[420px]');

    rerender(<InterventionMediaItem m={m} label="Position" fullWidthImage />);
    expect(screen.getByRole('img')).toHaveClass('w-full');
    expect(screen.getByRole('img')).not.toHaveClass('max-h-[420px]');
  });

  it('renders only an open link for a website', () => {
    render(
      <InterventionMediaItem
        m={{ kind: 'external', media_type: 'website', url: 'https://example.com/site' }}
        label="Site"
      />
    );
    expect(linkHref('Open link')).toBe('https://example.com/site');
    expect(screen.queryByTestId('video-player')).not.toBeInTheDocument();
  });

  it('leaves the link out with showLink off, for a header link instead', () => {
    render(
      <InterventionMediaItem
        m={{ kind: 'external', media_type: 'image', url: 'https://example.com/a.png' }}
        label="Position"
        showLink={false}
      />
    );
    expect(screen.getByRole('img', { name: 'Position' })).toBeInTheDocument();
    expect(screen.queryByText('Open link')).not.toBeInTheDocument();
  });

  it('renders no link when the URL is not http(s)', () => {
    const { container } = render(
      <InterventionMediaItem
        m={{ kind: 'file', media_type: 'website', file_path: 'uploads/page.html' }}
        label="Local"
      />
    );
    expect(container).toBeEmptyDOMElement();
  });

  describe('MediaOpenLink', () => {
    it('names the item it opens', () => {
      render(
        <MediaOpenLink
          m={{ kind: 'file', media_type: 'pdf', file_url: 'https://example.com/doc.pdf' }}
          label="Sheet"
        />
      );
      expect(screen.getByRole('link', { name: 'Open PDF: Sheet' })).toHaveAttribute(
        'href',
        'https://example.com/doc.pdf'
      );
    });

    it('renders nothing without an http(s) URL', () => {
      const { container } = render(
        <MediaOpenLink m={{ kind: 'file', media_type: 'pdf', file_path: '/doc.pdf' }} label="x" />
      );
      expect(container).toBeEmptyDOMElement();
    });
  });
});
