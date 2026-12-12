/* rtw88 (lwfinger, current) on Linux 5.10: the few newer kernel APIs it uses, rebuilt from 5.10 primitives.
 * Force-included in every file (ccflags -include). Behaviour is the same as upstream's helpers. */
#ifndef PT_RTW88_COMPAT_H
#define PT_RTW88_COMPAT_H
#include <linux/version.h>
#include <linux/mutex.h>
#include <linux/spinlock.h>
#include <linux/property.h>
#include <linux/etherdevice.h>
#include <linux/bitfield.h>

#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 5, 0)
/* scoped guards (linux/cleanup.h, 6.5): unlock when the variable goes out of scope */
#define __PT_CAT2(a, b) a##b
#define __PT_CAT(a, b) __PT_CAT2(a, b)
static inline void __pt_mutex_unlock(struct mutex **m) { if (*m) mutex_unlock(*m); }
struct __pt_spin_guard { spinlock_t *l; unsigned long f; };
static inline void __pt_spin_unlock(struct __pt_spin_guard *g) { spin_unlock_irqrestore(g->l, g->f); }
#define guard(kind) __pt_guard_##kind
#define __pt_guard_mutex(m) \
	struct mutex *__PT_CAT(__pt_g, __LINE__) __attribute__((cleanup(__pt_mutex_unlock))) = \
		({ mutex_lock(m); (m); })
#define __pt_guard_spinlock_irqsave(lk) \
	struct __pt_spin_guard __PT_CAT(__pt_g, __LINE__) __attribute__((cleanup(__pt_spin_unlock))) = \
		({ struct __pt_spin_guard __t = { (lk), 0 }; spin_lock_irqsave(__t.l, __t.f); __t; })
#endif

#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 16, 0)
/* device_get_mac_address(dev, addr): 0 on success since 5.16; before, (dev, addr, len) returned the address or NULL */
static inline int __pt_device_get_mac_address(struct device *dev, u8 *addr)
{
	return device_get_mac_address(dev, (char *)addr, ETH_ALEN) ? 0 : -ENOENT;
}
#define device_get_mac_address(dev, addr) __pt_device_get_mac_address(dev, addr)
#endif

#if !defined(FIELD_PREP_CONST) && !defined(PT_NO_FIELD_PREP_CONST)
#define FIELD_PREP_CONST(mask, val) (((typeof(mask))(val) << __bf_shf(mask)) & (mask))
#endif

/* Realtek SDIO ids (linux/mmc/sdio_ids.h gained them after 5.10; same values as upstream) */
#include <linux/mmc/sdio_ids.h>
#define SDIO_VENDOR_ID_REALTEK			0x024c
#define SDIO_DEVICE_ID_REALTEK_RTW8723BS	0xb723
#define SDIO_DEVICE_ID_REALTEK_RTW8821BS	0xb821
#define SDIO_DEVICE_ID_REALTEK_RTW8822BS	0xb822
#define SDIO_DEVICE_ID_REALTEK_RTW8821CS	0xc821
#define SDIO_DEVICE_ID_REALTEK_RTW8822CS	0xc822
#define SDIO_DEVICE_ID_REALTEK_RTW8723CS	0xb703
#define SDIO_DEVICE_ID_REALTEK_RTW8723DS_2ANT	0xd723
#define SDIO_DEVICE_ID_REALTEK_RTW8723DS_1ANT	0xd724
#define SDIO_DEVICE_ID_REALTEK_RTW8821DS	0xd821

#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 7, 0)
/* ieee80211_purge_tx_queue: exported since 6.x; same loop as mac80211 status.c */
#include <net/mac80211.h>
static inline void __pt_purge_tx_queue(struct ieee80211_hw *hw, struct sk_buff_head *skbs)
{
	struct sk_buff *skb;
	while ((skb = __skb_dequeue(skbs)))
		ieee80211_free_txskb(hw, skb);
}
#define ieee80211_purge_tx_queue(hw, skbs) __pt_purge_tx_queue(hw, skbs)
#endif
#endif
