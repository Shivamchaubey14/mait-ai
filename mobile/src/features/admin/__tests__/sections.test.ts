import { ADMIN_SECTIONS, visibleSections } from '../sections';

const keys = (allowed?: string[] | null, role?: string) =>
  visibleSections(allowed, role).map(section => section.key);

describe('admin app sections', () => {
  it('lists every link the portal aside has, in the same order', () => {
    expect(ADMIN_SECTIONS.map(s => s.label)).toEqual([
      'Dashboard',
      'SAP upload',
      'SUGAM Compiler',
      'SAP Sale Generator',
      'SAP Mappings',
      'AI events',
      'AI service requests',
      'AI verification',
      'Maits',
      'MPPs',
      'Assignment',
      'Members',
      'Non-members',
      'Inventory',
      'Products',
      'Rates',
      'Indents',
      'Stores',
      'Leaderboard',
      'Pregnancy',
      'Exceptions',
      'Reports',
      'Download SUGAM Format',
      'Mait payment',
      'Users & roles',
      'Super OTP',
      'OTP pipeline',
      'Zones',
      'Audit log',
      'Backup',
    ]);
  });

  it('gives the SUGAM and SAP tools to whoever holds SAP upload', () => {
    expect(keys(['uploads'], 'admin')).toEqual(['uploads', 'sugam-compile', 'sap-sale', 'sap-mappings']);
  });

  it('rides AI service requests on AI events and Download SUGAM on Reports', () => {
    expect(keys(['ai-events', 'reports'], 'admin')).toEqual([
      'ai-events',
      'ai-service-requests',
      'reports',
      'sugam',
    ]);
  });

  it('shows Backup to a Super Admin only', () => {
    expect(keys(null, 'super_admin')).toContain('backup');
    expect(keys(null, 'admin')).not.toContain('backup');
    expect(keys(['dashboard'], 'admin')).not.toContain('backup');
  });
});
