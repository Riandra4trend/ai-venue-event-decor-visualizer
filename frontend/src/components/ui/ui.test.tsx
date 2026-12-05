import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/api/errors';
import { NOT_SET } from '@/lib/format';
import { renderWithProviders } from '@/test/utils';
import {
  Button,
  ColorInput,
  DataTable,
  Field,
  FileDrop,
  Input,
  Modal,
  Pagination,
  pageItems,
  ProgressBar,
  Select,
  Switch,
  Tab,
  TabList,
  TabPanel,
  Tabs,
  toast,
  useConfirm,
  useToastStore,
} from './index';

beforeEach(() => {
  useToastStore.getState().clear();
});

describe('Modal', () => {
  function Harness({ dismissible = true }: { dismissible?: boolean }) {
    const [open, setOpen] = useState(false);
    return (
      <>
        <Button onClick={() => setOpen(true)}>Open</Button>
        <Modal
          open={open}
          onClose={() => setOpen(false)}
          title="Edit venue"
          description="Change the name"
          dismissible={dismissible}
          footer={<Button onClick={() => setOpen(false)}>Save</Button>}
        >
          <Input aria-label="Name" />
        </Modal>
      </>
    );
  }

  it('traps focus, closes on Escape and restores focus to the trigger', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const trigger = screen.getByRole('button', { name: 'Open' });
    await user.click(trigger);
    const dialog = screen.getByRole('dialog', { name: 'Edit venue' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(dialog).toHaveAccessibleDescription('Change the name');
    await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement));

    // Tab from the last focusable element wraps to the first one (focus trap).
    const save = within(dialog).getByRole('button', { name: 'Save' });
    save.focus();
    await user.tab();
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    expect(document.activeElement).not.toBe(save);

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it('ignores Escape and the close button while not dismissible', async () => {
    const user = userEvent.setup();
    render(<Harness dismissible={false} />);
    await user.click(screen.getByRole('button', { name: 'Open' }));
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tutup' })).toBeDisabled();
  });
});

describe('useConfirm', () => {
  function Harness({ onConfirm, onResult, requireText }: { onConfirm?: () => unknown; onResult: (ok: boolean) => void; requireText?: string }) {
    const confirm = useConfirm();
    return (
      <Button onClick={() => void confirm({ title: 'Delete venue?', message: 'Gone forever', tone: 'danger', onConfirm, requireText }).then(onResult)}>
        Delete
      </Button>
    );
  }

  it('resolves true only after onConfirm succeeds; keeps the dialog open on failure', async () => {
    const onResult = vi.fn();
    const onConfirm = vi.fn().mockRejectedValueOnce(new ApiError({ status: 409, code: 'venue.in_use', message: 'Venue dipakai acara' })).mockResolvedValueOnce(undefined);
    const { user } = renderWithProviders(<Harness onConfirm={onConfirm} onResult={onResult} />);
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Delete venue?' });
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Batal' })).toHaveFocus()); // danger → focus Cancel
    await user.click(within(dialog).getByRole('button', { name: 'Konfirmasi' }));
    expect(await within(dialog).findByText('Venue dipakai acara')).toBeInTheDocument();
    expect(onResult).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole('button', { name: 'Konfirmasi' }));
    await waitFor(() => expect(onResult).toHaveBeenCalledWith(true));
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('resolves false on cancel and requires the typed phrase', async () => {
    const onResult = vi.fn();
    const { user } = renderWithProviders(<Harness onResult={onResult} requireText="HAPUS" />);
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    const confirmButton = screen.getByRole('button', { name: 'Konfirmasi' });
    expect(confirmButton).toBeDisabled();
    await user.type(screen.getByLabelText(/Ketik/), 'HAPUS');
    expect(confirmButton).toBeEnabled();
    await user.click(screen.getByRole('button', { name: 'Batal' }));
    await waitFor(() => expect(onResult).toHaveBeenCalledWith(false));
  });
});

describe('toast', () => {
  it('merges identical toasts, localizes errors and caps the stack', () => {
    renderWithProviders(<p>page</p>);
    act(() => {
      toast.success('Tersimpan');
      toast.success('Tersimpan');
      toast.error(new ApiError({ status: 0, code: 'network_error' }));
    });
    expect(useToastStore.getState().toasts).toHaveLength(2);
    expect(screen.getByRole('alert')).toHaveTextContent('Tidak dapat terhubung ke server');
    expect(screen.getByRole('status')).toHaveTextContent('Tersimpan');
    act(() => {
      for (let i = 0; i < 6; i++) toast.info(`info ${i}`);
    });
    expect(useToastStore.getState().toasts).toHaveLength(4);
  });

  it('runs actions and dismisses', async () => {
    const undo = vi.fn();
    const { user } = renderWithProviders(<p>page</p>);
    act(() => {
      toast.show({ message: 'Item dihapus', action: { label: 'Urungkan', onClick: undo }, duration: 0 });
    });
    await user.click(screen.getByRole('button', { name: 'Urungkan' }));
    expect(undo).toHaveBeenCalled();
    expect(useToastStore.getState().toasts).toHaveLength(0);
  });
});

describe('Field & controls', () => {
  it('wires label, hint, error and required state to the control', () => {
    render(
      <Field label="Nama venue" hint="Seperti di undangan" error="Wajib diisi" required>
        <Input />
      </Field>,
    );
    const input = screen.getByLabelText(/Nama venue/);
    expect(input).toBeRequired();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAccessibleDescription('Wajib diisi Seperti di undangan');
  });

  it('renders a native select with a placeholder', () => {
    render(
      <Field label="Jenis">
        <Select value="" onChange={() => undefined} placeholder="Pilih" options={[{ value: 'a', label: 'A' }]} />
      </Field>,
    );
    expect(screen.getByLabelText('Jenis')).toHaveDisplayValue('Pilih');
  });

  it('toggles a switch', async () => {
    const user = userEvent.setup();
    function S() {
      const [on, setOn] = useState(false);
      return <Switch checked={on} onCheckedChange={setOn} label="Mode malam" />;
    }
    render(<S />);
    const sw = screen.getByRole('switch', { name: 'Mode malam' });
    expect(sw).toHaveAttribute('aria-checked', 'false');
    await user.click(sw);
    expect(sw).toHaveAttribute('aria-checked', 'true');
    sw.focus();
    await user.keyboard(' ');
    expect(sw).toHaveAttribute('aria-checked', 'false');
  });

  it('reports determinate and indeterminate progress', () => {
    const { rerender } = render(<ProgressBar value={0.426} label="Mengunggah" />);
    expect(screen.getByRole('progressbar', { name: 'Mengunggah' })).toHaveAttribute('aria-valuenow', '43');
    rerender(<ProgressBar value={null} label="Memproses" />);
    expect(screen.getByRole('progressbar', { name: 'Memproses' })).not.toHaveAttribute('aria-valuenow');
  });
});

describe('ColorInput', () => {
  function Harness({ onChange }: { onChange: (hex: string) => void }) {
    const [value, setValue] = useState('#9F1239');
    return (
      <Field label="Warna">
        <ColorInput
          value={value}
          onChange={(hex) => {
            setValue(hex);
            onChange(hex);
          }}
          swatches={['#b3001b', '#2E7D32', 'nonsense']}
        />
      </Field>
    );
  }

  it('emits normalized colors only and restores invalid drafts', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const input = screen.getByLabelText('Warna');
    await user.clear(input);
    await user.type(input, 'abc');
    expect(onChange).not.toHaveBeenCalled();
    await user.tab(); // blur expands #ABC
    expect(onChange).toHaveBeenLastCalledWith('#AABBCC');
    await user.clear(input);
    await user.type(input, '12zz');
    await user.tab();
    expect(input).toHaveValue('#AABBCC');
    expect(screen.getByText('Masukkan kode warna hex, misalnya #9F1239.')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /^Gunakan/ })).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: 'Gunakan #B3001B' }));
    expect(onChange).toHaveBeenLastCalledWith('#B3001B');
    expect(screen.getByRole('button', { name: 'Gunakan #B3001B' })).toHaveAttribute('aria-pressed', 'true');
  });
});

describe('FileDrop', () => {
  it('accepts valid files and explains rejections', async () => {
    const onFiles = vi.fn();
    const onReject = vi.fn();
    render(<FileDrop onFiles={onFiles} onReject={onReject} accept="image/jpeg,.jpg,.png" maxSizeMB={1} multiple maxFiles={2} />);
    const input = screen.getByLabelText('Seret & lepas file di sini', { selector: 'input' });
    const ok = new File(['x'], 'aisle.jpg', { type: 'image/jpeg' });
    const big = new File([new Uint8Array(2 * 1024 * 1024)], 'huge.png', { type: 'image/png' });
    const pdf = new File(['%PDF'], 'quote.pdf', { type: 'application/pdf' });
    const empty = new File([], 'empty.jpg', { type: 'image/jpeg' });
    fireEvent.change(input, { target: { files: [ok, big, pdf, empty] } });
    expect(onFiles).toHaveBeenCalledWith([ok]);
    expect(onReject.mock.calls[0]![0].map((r: { reason: string }) => r.reason)).toEqual(['size', 'type', 'empty']);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('huge.png lebih besar dari 1 MB.');
    expect(alert).toHaveTextContent('quote.pdf: jenis file ini tidak didukung.');
    expect(alert).toHaveTextContent('empty.jpg kosong.');
    expect(screen.getByText(/Format: JPG, PNG/)).toBeInTheDocument();
  });

  it('enforces the file count including existing files', () => {
    const onFiles = vi.fn();
    render(<FileDrop onFiles={onFiles} multiple maxFiles={3} existingCount={2} />);
    const files = ['a', 'b'].map((n) => new File(['x'], `${n}.jpg`, { type: 'image/jpeg' }));
    fireEvent.change(screen.getByLabelText('Seret & lepas file di sini', { selector: 'input' }), { target: { files } });
    expect(onFiles).toHaveBeenCalledWith([files[0]]);
    expect(screen.getByRole('alert')).toHaveTextContent('Maksimal 3 file');
  });
});

describe('Pagination', () => {
  it('computes page items with gaps', () => {
    expect(pageItems(1, 5)).toEqual([1, 2, 3, 4, 5]);
    expect(pageItems(10, 20)).toEqual([1, 'gap', 9, 10, 11, 'gap', 20]);
    expect(pageItems(1, 20)).toEqual([1, 2, 'gap', 20]);
    expect(pageItems(1, 0)).toEqual([]);
  });

  it('moves by offset and announces the range', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Pagination total={95} limit={20} offset={20} onChange={onChange} />);
    expect(screen.getByText('Menampilkan 21–40 dari 95')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Halaman 2' })).toHaveAttribute('aria-current', 'page');
    await user.click(screen.getByRole('button', { name: 'Halaman berikutnya' }));
    expect(onChange).toHaveBeenLastCalledWith(40);
    await user.click(screen.getByRole('button', { name: 'Halaman 5' }));
    expect(onChange).toHaveBeenLastCalledWith(80);
  });
});

describe('DataTable', () => {
  const rows = [
    { id: 'a', name: 'Ballroom Melati', guests: 500 },
    { id: 'b', name: 'aula Kenanga', guests: null },
    { id: 'c', name: 'Garden Mawar', guests: 150 },
  ];
  const columns = [
    { id: 'name', header: 'Nama', cell: (r: (typeof rows)[number]) => r.name, sortValue: (r: (typeof rows)[number]) => r.name },
    { id: 'guests', header: 'Tamu', cell: (r: (typeof rows)[number]) => r.guests ?? NOT_SET, sortValue: (r: (typeof rows)[number]) => r.guests, align: 'right' as const },
  ];

  it('sorts (nulls last) and exposes aria-sort', async () => {
    const user = userEvent.setup();
    render(<DataTable columns={columns} rows={rows} getRowId={(r) => r.id} caption="Venues" />);
    const names = () => screen.getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell')[0]!.textContent);
    await user.click(screen.getByRole('button', { name: 'Urutkan berdasarkan Tamu' }));
    expect(screen.getByRole('columnheader', { name: /Tamu/ })).toHaveAttribute('aria-sort', 'ascending');
    expect(names()).toEqual(['Garden Mawar', 'Ballroom Melati', 'aula Kenanga']);
    await user.click(screen.getByRole('button', { name: 'Urutkan berdasarkan Tamu' }));
    expect(names()).toEqual(['Ballroom Melati', 'Garden Mawar', 'aula Kenanga']);
    await user.click(screen.getByRole('button', { name: 'Urutkan berdasarkan Nama' }));
    expect(names()).toEqual(['aula Kenanga', 'Ballroom Melati', 'Garden Mawar']);
  });

  it('opens rows with the keyboard and shows the empty state', async () => {
    const user = userEvent.setup();
    const onRowClick = vi.fn();
    const { rerender } = render(<DataTable columns={columns} rows={rows} getRowId={(r) => r.id} onRowClick={onRowClick} rowLabel={(r) => `Buka ${r.name}`} />);
    screen.getByRole('row', { name: 'Buka Garden Mawar' }).focus();
    await user.keyboard('{Enter}');
    expect(onRowClick).toHaveBeenCalledWith(rows[2]);
    rerender(<DataTable columns={columns} rows={[]} getRowId={(r) => r.id} />);
    expect(screen.getByText('Tidak ada data untuk ditampilkan')).toBeInTheDocument();
  });
});

describe('Tabs', () => {
  it('follows the WAI-ARIA tabs pattern', async () => {
    const user = userEvent.setup();
    render(
      <Tabs defaultValue="photos">
        <TabList label="Bagian venue">
          <Tab value="photos">Foto</Tab>
          <Tab value="markers">Marker</Tab>
          <Tab value="notes" disabled>
            Catatan
          </Tab>
          <Tab value="rights">Hak foto</Tab>
        </TabList>
        <TabPanel value="photos">Panel foto</TabPanel>
        <TabPanel value="markers">Panel marker</TabPanel>
        <TabPanel value="rights">Panel hak</TabPanel>
      </Tabs>,
    );
    const photos = screen.getByRole('tab', { name: 'Foto' });
    expect(photos).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel', { name: 'Foto' })).toHaveTextContent('Panel foto');
    photos.focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'Marker' })).toHaveFocus();
    expect(screen.getByRole('tabpanel', { name: 'Marker' })).toHaveTextContent('Panel marker');
    await user.keyboard('{ArrowRight}'); // skips the disabled tab
    expect(screen.getByRole('tab', { name: 'Hak foto' })).toHaveAttribute('aria-selected', 'true');
    await user.keyboard('{Home}');
    expect(photos).toHaveAttribute('tabindex', '0');
    expect(screen.getByRole('tab', { name: 'Hak foto' })).toHaveAttribute('tabindex', '-1');
  });
});
