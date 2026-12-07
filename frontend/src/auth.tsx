import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'
import type { User } from './types'
import { api, clearSession, getStoredUser, saveSession } from './api'

interface AuthCtx {
  user: User | null
  login: (username: string, password: string) => Promise<void>
  logout: () => void
}

const Ctx = createContext<AuthCtx>(null as unknown as AuthCtx)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(() => getStoredUser<User>())

  const value = useMemo<AuthCtx>(
    () => ({
      user,
      async login(username, password) {
        const data = await api.post<{ token: string; user: User }>('/api/auth/login', {
          username,
          password,
        })
        saveSession(data.token, data.user)
        setUser(data.user)
      },
      logout() {
        clearSession()
        setUser(null)
      },
    }),
    [user],
  )

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth() {
  return useContext(Ctx)
}
