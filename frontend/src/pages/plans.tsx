// pages/plans.tsx
import React, { useEffect, useState } from 'react';
import axios from 'axios';
import PlanCard from '../components/PlanCard';
import ProgressBar from '../components/ProgressBar';
import { PlusIcon } from '@heroicons/react/outline';

interface Overview {
  monthly_budget: number;
  spent: number;
  remaining: number;
  progress: number;
}

const PlansPage: React.FC = () => {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [goals, setGoals] = useState<any[]>([]);

  // Fetch overview & goals on mount
  useEffect(() => {
    const fetchData = async () => {
      try {
        // Assuming initData provides user_id in query params
        const userId = (new URLSearchParams(window.location.search)).get('user_id') || '';
        const [ovRes, goalsRes] = await Promise.all([
          axios.get(`/api/plans/overview?user_id=${userId}`),
          axios.get(`/api/goals?user_id=${userId}`),
        ]);
        setOverview(ovRes.data);
        setGoals(goalsRes.data);
      } catch (e) {
        console.error('Error loading plans data', e);
      }
    };
    fetchData();
  }, []);

  const handleAddGoal = () => {
    // Open BottomSheet (implementation in UI library) – placeholder
    alert('Yangi maqsad yaratish formasi ochiladi');
  };

  return (
    <div className="p-4 bg-gray-50 min-h-screen font-sans">
      <h1 className="text-2xl font-bold mb-4">Rejalar</h1>

      {overview && (
        <div className="bg-white rounded-xl shadow p-4 mb-6">
          <h2 className="font-semibold mb-2">Oylik byudjet</h2>
          <div className="flex items-center justify-between mb-2">
            <div>Jami byudjet</div>
            <div>{overview.monthly_budget.toLocaleString('uz-UZ')} UZS</div>
          </div>
          <div className="flex items-center justify-between mb-2">
            <div>Sarflangan</div>
            <div>{overview.spent.toLocaleString('uz-UZ')} UZS</div>
          </div>
          <div className="flex items-center justify-between mb-2">
            <div>Qolgan</div>
            <div>{overview.remaining.toLocaleString('uz-UZ')} UZS</div>
          </div>
          <ProgressBar percent={overview.progress} />
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-6">
        <div className="bg-white rounded-xl shadow p-4">
          <h3 className="font-semibold mb-2">Moliyaviy maqsadlar</h3>
          {goals.map(g => (
            <PlanCard key={g.id} goal={g} />
          ))}
        </div>
        <div className="bg-white rounded-xl shadow p-4">
          <h3 className="font-semibold mb-2">Budjet rejalashtirish</h3>
          <p className="text-sm text-gray-500">[Budjet komponenti keyingi bosqichda qo‘shiladi]</p>
        </div>
        <div className="bg-white rounded-xl shadow p-4">
          <h3 className="font-semibold mb-2">Qarz nazorati</h3>
          <p className="text-sm text-gray-500">[Qarz komponenti keyingi bosqichda qo‘shiladi]</p>
        </div>
        <div className="bg-white rounded-xl shadow p-4">
          <h3 className="font-semibold mb-2">Rejalashtirilgan to‘lovlar</h3>
          <p className="text-sm text-gray-500">[To‘lov komponenti keyingi bosqichda qo‘shiladi]</p>
        </div>
      </div>

      <button
        onClick={handleAddGoal}
        className="flex items-center gap-2 bg-indigo-600 text-white px-4 py-2 rounded-full hover:bg-indigo-700 transition"
      >
        <PlusIcon className="w-5 h-5" />
        Yangi maqsad qo‘shish
      </button>
    </div>
  );
};

export default PlansPage;
