import { createRouter, createWebHistory } from 'vue-router'
import { useAuth } from '../stores/auth'
import { isTMA, webApp } from '../env/tma'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: () => import('../views/LoginView.vue') },
    { path: '/', component: () => import('../views/DashboardView.vue') },
    { path: '/bots/new', component: () => import('../views/BotWizardView.vue') },
    { path: '/bots/:id', name: 'bot-detail', component: () => import('../views/BotDetailView.vue') },
    { path: '/preview', component: () => import('../views/PreviewView.vue') },
    { path: '/profile', component: () => import('../views/ProfileView.vue') },
    { path: '/admin/users', component: () => import('../views/admin/AdminUsersView.vue'), meta: { admin: true } },
    {
      path: '/admin/invites',
      component: () => import('../views/admin/AdminInvitesView.vue'),
      meta: { admin: true },
    },
    {
      path: '/admin/system',
      component: () => import('../views/admin/AdminSystemView.vue'),
      meta: { admin: true },
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
router.beforeEach((to) => {
  const auth = useAuth()
  if (to.path !== '/login' && !auth.user) return { path: '/login', query: { next: to.fullPath } }
  if (to.meta.admin && auth.user?.role !== 'admin') return '/'
  if (to.path === '/login' && auth.user) return '/'
})
const goBack = () => router.back()
router.afterEach((to) => {
  if (!isTMA.value) return
  const button = webApp()?.BackButton
  button?.offClick(goBack)
  if (to.path.startsWith('/bots/') || to.path.startsWith('/admin/')) {
    button?.show()
    button?.onClick(goBack)
  } else button?.hide()
})
