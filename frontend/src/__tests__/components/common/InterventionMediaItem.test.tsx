import { render, screen } from '@testing-library/react';
import InterventionMediaItem, {
  MediaOpenLink,
  showsAsLinkOnly,
} from '@/components/common/InterventionMediaItem';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
jest.mock('react-player', () =>
  Object.assign(
    function ReactPlayer(props: { url: string }) {
      return <div data-testid="video-player" data-url={props.url} />;
    },
    { canPlay: jest.requireActual('react-player').default.canPlay }
  )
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
    expect(screen.getByTitle('Sheet')).toHaveAttribute(
      'src',
      'https://example.com/doc.pdf#navpanes=0'
    );
    expect(linkHref('Open PDF')).toBe('https://example.com/doc.pdf');
  });

  it('shows only the Open PDF link where the browser has no PDF viewer', () => {
    Object.defineProperty(navigator, 'pdfViewerEnabled', { value: false, configurable: true });
    try {
      render(
        <InterventionMediaItem
          m={{ kind: 'file', media_type: 'pdf', file_url: 'https://example.com/doc.pdf' }}
          label="Sheet"
        />
      );
      expect(screen.queryByTitle('Sheet')).not.toBeInTheDocument();
      expect(linkHref('Open PDF')).toBe('https://example.com/doc.pdf');
    } finally {
      delete (navigator as { pdfViewerEnabled?: boolean }).pdfViewerEnabled;
    }
  });

  it('keeps a PDF address that already has a #fragment as it is', () => {
    render(
      <InterventionMediaItem
        m={{ kind: 'file', media_type: 'pdf', file_url: 'https://example.com/doc.pdf#page=2' }}
        label="Sheet"
      />
    );
    expect(screen.getByTitle('Sheet')).toHaveAttribute('src', 'https://example.com/doc.pdf#page=2');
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

  it('caps the image height by default and fills the width with fullWidth', () => {
    const m = {
      kind: 'external' as const,
      media_type: 'image' as const,
      url: 'https://example.com/a.png',
    };
    const { rerender } = render(<InterventionMediaItem m={m} label="Position" />);
    expect(screen.getByRole('img')).toHaveClass('max-h-[420px]');

    rerender(<InterventionMediaItem m={m} label="Position" fullWidth />);
    expect(screen.getByRole('img')).toHaveClass('w-full');
    expect(screen.getByRole('img')).not.toHaveClass('max-h-[420px]');
  });

  it('keeps a PDF narrow and centred by default and fills the width with fullWidth', () => {
    const m = {
      kind: 'file' as const,
      media_type: 'pdf' as const,
      file_url: 'https://example.com/doc.pdf',
    };
    const { rerender } = render(<InterventionMediaItem m={m} label="Sheet" />);
    expect(screen.getByTitle('Sheet')).toHaveClass('max-w-96', 'mx-auto');

    rerender(<InterventionMediaItem m={m} label="Sheet" fullWidth />);
    expect(screen.getByTitle('Sheet')).toHaveClass('w-full');
    expect(screen.getByTitle('Sheet')).not.toHaveClass('max-w-96');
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

describe('showsAsLinkOnly', () => {
  it('is true for websites and for video no player can play', () => {
    expect(showsAsLinkOnly({ kind: 'external', media_type: 'website', url: 'https://e.x/s' })).toBe(
      true
    );
    expect(
      showsAsLinkOnly({ kind: 'external', media_type: 'video', url: 'https://e.x/page' })
    ).toBe(true);
  });

  it('is false for playable video, images and PDFs', () => {
    expect(
      showsAsLinkOnly({ kind: 'external', media_type: 'video', url: 'https://e.x/v.mp4' })
    ).toBe(false);
    expect(showsAsLinkOnly({ kind: 'external', media_type: 'image', url: 'https://e.x/i' })).toBe(
      false
    );
    expect(showsAsLinkOnly({ kind: 'file', media_type: 'pdf', file_url: 'https://e.x/d' })).toBe(
      false
    );
  });

  it('is true for a PDF where the browser has no PDF viewer', () => {
    Object.defineProperty(navigator, 'pdfViewerEnabled', { value: false, configurable: true });
    try {
      expect(showsAsLinkOnly({ kind: 'file', media_type: 'pdf', file_url: 'https://e.x/d' })).toBe(
        true
      );
    } finally {
      delete (navigator as { pdfViewerEnabled?: boolean }).pdfViewerEnabled;
    }
  });
});

describe('InterventionMediaItem with an unplayable video', () => {
  it('renders the open link instead of a player', () => {
    render(
      <InterventionMediaItem
        m={{ kind: 'external', media_type: 'video', url: 'https://e.x/page' }}
        label="Course"
      />
    );
    expect(screen.queryByTestId('video-player')).not.toBeInTheDocument();
    expect(linkHref('Open link')).toBe('https://e.x/page');
  });
});
