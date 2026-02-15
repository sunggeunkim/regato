import { useState, useEffect, useCallback } from "react";
import { listSocialAccounts, connectSocial, disconnectSocial } from "../api";

export default function SocialConnect() {
  const [accounts, setAccounts] = useState([]);

  const fetch = useCallback(async () => {
    const data = await listSocialAccounts();
    setAccounts(data.accounts || []);
  }, []);

  useEffect(() => { fetch(); }, [fetch]);

  const platforms = ["instagram", "youtube", "tiktok"];

  return (
    <div className="border border-gray-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-gray-700 mb-3">Connected Accounts</h3>
      <div className="space-y-2">
        {platforms.map(p => {
          const connected = accounts.find(a => a.platform === p);
          return (
            <div key={p} className="flex items-center justify-between text-sm">
              <span className="capitalize text-gray-700">{p}</span>
              {connected ? (
                <button onClick={() => { disconnectSocial(connected.id); fetch(); }} className="text-xs text-red-400 hover:text-red-600">Disconnect</button>
              ) : (
                <button onClick={() => connectSocial(p)} className="text-xs text-blue-600 hover:text-blue-700">Connect</button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
