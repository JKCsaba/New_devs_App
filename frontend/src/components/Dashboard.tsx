import React, { useEffect, useState } from "react";
import { RevenueSummary } from "./RevenueSummary";
import { SecureAPI } from "../lib/secureApi";
import { useAuth } from "../contexts/AuthContext.new";

interface Property { id: string; name: string; timezone: string }

const TenantDashboard: React.FC = () => {
  const [properties, setProperties] = useState<Property[]>([]);
  const [selectedProperty, setSelectedProperty] = useState('');
  // March 2024 is the reporting period supplied in the assignment's seed data.
  const [reportingMonth, setReportingMonth] = useState('2024-03');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [year, month] = reportingMonth.split('-').map(Number);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    SecureAPI.getDashboardProperties().then((result) => {
      if (!active) return;
      setProperties(result);
      setSelectedProperty(result[0]?.id || '');
    }).catch((err) => {
      if (active) setError(err instanceof Error ? err.message : 'Failed to load properties');
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [retry]);

  return (
    <div className="p-4 lg:p-6 min-h-full">
      <div className="max-w-7xl mx-auto">
        <h1 className="text-2xl font-bold mb-6 text-gray-900">Property Management Dashboard</h1>

        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-4 lg:p-6">
          <div className="mb-6">
            <div className="flex flex-col sm:flex-row sm:justify-between sm:items-start gap-4">
              <div>
                <h2 className="text-lg lg:text-xl font-medium text-gray-900 mb-2">Revenue Overview</h2>
                <p className="text-sm lg:text-base text-gray-600">
                  Monthly performance insights for your properties
                </p>
              </div>
              
              {/* Property Selector */}
              <div className="flex flex-col sm:items-end">
                <label htmlFor="reporting-month" className="text-xs font-medium text-gray-700 mb-1">Reporting month</label>
                <input
                  id="reporting-month" type="month" min="0002-01" max="9998-12"
                  value={reportingMonth}
                  onChange={(e) => { if (e.target.value) setReportingMonth(e.target.value); }}
                  className="mb-3 px-3 py-2 border border-gray-300 rounded-md text-sm"
                />
                <label htmlFor="revenue-property" className="text-xs font-medium text-gray-700 mb-1">Select Property</label>
                <select
                  id="revenue-property"
                  disabled={loading || properties.length === 0}
                  value={selectedProperty}
                  onChange={(e) => setSelectedProperty(e.target.value)}
                  className="block w-full sm:w-auto min-w-[200px] px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-blue-500 focus:border-blue-500 text-sm"
                >
                  {properties.map((property) => (
                    <option key={property.id} value={property.id}>
                      {property.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>

          <div className="space-y-6">
            {loading ? <p role="status">Loading properties...</p> : error ? (
              <div role="alert" className="text-red-600">
                <p>{error}</p>
                <button onClick={() => setRetry((value) => value + 1)} className="mt-2 underline">Try again</button>
              </div>
            ) : selectedProperty ? (
              <>
                <p className="text-sm text-gray-500">Check-in dates use the property timezone: {properties.find((p) => p.id === selectedProperty)?.timezone}</p>
                <RevenueSummary key={`${selectedProperty}:${reportingMonth}`} propertyId={selectedProperty} month={month} year={year} />
              </>
            ) : <p>No properties are available for this account.</p>}
          </div>
        </div>
      </div>
    </div>
  );
};

const Dashboard: React.FC = () => {
  const { user } = useAuth();
  return <TenantDashboard key={`${user?.id}:${user?.tenant_id}`} />;
};

export default Dashboard;
