import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { AIImage, BeforeAfter, clampView, ImagePins, zoomAt, ZoomableImage } from './index';

describe('AIImage', () => {
  it('always labels AI images (localized) and hides the label for originals', async () => {
    const { rerender } = render(<AIImage src="/files/p.png" alt="Pelaminan merah" />);
    expect(screen.getByAltText('Pelaminan merah')).toBeInTheDocument();
    expect(screen.getByText('Pratinjau AI')).toBeInTheDocument();
    rerender(<AIImage src="/files/p.png" alt="Inspirasi" variant="inspiration" />);
    expect(screen.getByText('Inspirasi — bukan dari katalog')).toBeInTheDocument();
    rerender(<AIImage src="/files/venue.jpg" alt="Foto asli" variant="none" />);
    expect(screen.queryByText('Pratinjau AI')).toBeNull();
    await i18n.changeLanguage('en');
    try {
      rerender(<AIImage src="/files/p.png" alt="Capture" variant="ar" />);
      expect(screen.getByText('AR preview')).toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('id');
    }
  });

  it('shows an accessible fallback when the image fails', () => {
    const onError = vi.fn();
    render(<AIImage src="/files/missing.png" alt="Pratinjau lorong" onError={onError} />);
    fireEvent.error(screen.getByAltText('Pratinjau lorong'));
    expect(onError).toHaveBeenCalled();
    expect(screen.getByRole('img', { name: 'Pratinjau lorong' })).toHaveTextContent('Gambar tidak dapat dimuat');
    expect(screen.queryByText('Pratinjau AI')).toBeNull();
  });
});

describe('BeforeAfter', () => {
  it('is an accessible keyboard slider', async () => {
    const user = userEvent.setup();
    const onValueChange = vi.fn();
    render(<BeforeAfter beforeSrc="/b.jpg" afterSrc="/a.png" beforeAlt="Sebelum" afterAlt="Sesudah" onValueChange={onValueChange} />);
    const slider = screen.getByRole('slider', { name: 'Perbandingan sebelum dan sesudah' });
    expect(slider).toHaveAttribute('aria-valuenow', '50');
    expect(slider).toHaveAttribute('aria-valuetext', '50% menampilkan sesudah');
    slider.focus();
    await user.keyboard('{ArrowRight}');
    expect(slider).toHaveAttribute('aria-valuenow', '51');
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}');
    expect(slider).toHaveAttribute('aria-valuenow', '61');
    await user.keyboard('{PageDown}');
    expect(slider).toHaveAttribute('aria-valuenow', '51');
    await user.keyboard('{Home}');
    expect(slider).toHaveAttribute('aria-valuenow', '0');
    expect(slider).toHaveAttribute('aria-valuetext', '100% menampilkan sesudah');
    await user.keyboard('{End}{ArrowRight}');
    expect(slider).toHaveAttribute('aria-valuenow', '100');
    expect(onValueChange).toHaveBeenLastCalledWith(100);
    expect(screen.getByText('Pratinjau AI')).toBeInTheDocument();
  });
});

describe('ImagePins', () => {
  it('places pins with the keyboard and opens a pin popover', async () => {
    const user = userEvent.setup();
    const onAdd = vi.fn();
    render(
      <ImagePins
        src="/files/preview.png"
        alt="Opsi A"
        pins={[{ id: 'c1', x: 0.25, y: 0.4, title: 'Ibu Sri: bunganya lebih banyak di sini' }]}
        onAdd={onAdd}
        renderPopover={(pin, close) => (
          <div>
            <p>{pin.title}</p>
            <button type="button" onClick={close}>
              Tutup komentar
            </button>
          </div>
        )}
      />,
    );
    const box = screen.getByRole('application', { name: 'Opsi A — Taruh penanda di sini' });
    expect(box).toHaveAccessibleDescription(/Klik pada gambar/);
    box.focus();
    await user.keyboard('{ArrowRight}{ArrowDown}{Shift>}{ArrowDown}{/Shift}{Enter}');
    expect(onAdd).toHaveBeenCalledWith({ x: 0.52, y: 0.62 });

    const pin = screen.getByRole('button', { name: 'Penanda 1: Ibu Sri: bunganya lebih banyak di sini' });
    await user.click(pin);
    expect(pin).toHaveAttribute('aria-expanded', 'true');
    const popover = screen.getByRole('dialog', { name: 'Penanda 1' });
    expect(within(popover).getByRole('button', { name: 'Tutup komentar' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(pin).toHaveFocus();
  });

  it('is read-only without onAdd', () => {
    render(<ImagePins src="/x.png" alt="Opsi B" pins={[]} />);
    expect(screen.queryByRole('application')).toBeNull();
  });
});

describe('ZoomableImage', () => {
  it('zooms with keyboard and buttons and resets', async () => {
    const user = userEvent.setup();
    const onZoomChange = vi.fn();
    render(<ZoomableImage src="/files/p.jpg" alt="Foto lorong" onZoomChange={onZoomChange} />);
    const region = screen.getByRole('group', { name: /Foto lorong/ });
    expect(screen.getByText('Zoom 100%')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Perkecil' })).toBeDisabled();
    region.focus();
    await user.keyboard('+');
    expect(screen.getByText('Zoom 125%')).toBeInTheDocument();
    expect(onZoomChange).toHaveBeenLastCalledWith(1.25);
    await user.click(screen.getByRole('button', { name: 'Perbesar' }));
    expect(screen.getByText('Zoom 156%')).toBeInTheDocument();
    region.focus();
    await user.keyboard('0');
    expect(screen.getByText('Zoom 100%')).toBeInTheDocument();
  });

  it('keeps the content covering the viewport', () => {
    expect(clampView({ scale: 0.5, x: 10, y: 10 }, 400, 300, 1, 8)).toEqual({ scale: 1, x: 0, y: 0 });
    expect(clampView({ scale: 2, x: -1000, y: 50 }, 400, 300, 1, 8)).toEqual({ scale: 2, x: -400, y: 0 });
    const z = zoomAt({ scale: 1, x: 0, y: 0 }, 2, 100, 50);
    expect(z).toEqual({ scale: 2, x: -100, y: -50 }); // the point under the cursor stays put
  });
});
