'use client';

import RequireAuth from '@/components/RequireAuth';
import WorkflowList from '@/components/WorkflowList';

export default function WorkflowsPage() {
  return (
    <RequireAuth>
      <div className="min-h-screen">
        <WorkflowList />
      </div>
    </RequireAuth>
  );
}
