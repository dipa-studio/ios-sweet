#!/usr/bin/env python3
"""Decode the SWEET boot-progress marks (kernel patch 0095).

  sweet-marks.py [FILE] [--pull]

The kernel rewrites a record block into the LAST 4 KiB block of the userdata
partition on every sweet_mark() call, so after a hang the last step it
reached is still on disk. With --pull the block is read from a phone in
recovery over adb; otherwise FILE must be a 4096-byte dump of that block.

Layout: "SWEETMRK" | u32 version | u32 count | count * { u32 code, pad,
u64 a, u64 b }.
"""
import struct
import subprocess
import sys
import time

NAMES = {
    1: 'mtu3 probe entry',
    2: 'adt /sweet-usb found',
    3: 'ml_io_map(MAC)',
    4: 'ml_io_map(IPPC)',
    5: 'read IPPC_HW_ID',
    6: 'read IPPC_HW_SUB_ID',
    7: 'read IPPC_DEV_CAP',
    8: 'mt_powered() ok',
    9: 'read DEVICE_CONF/EP0CSR/MISC/PM',
    10: 'userdata geometry known (mark channel live)',
    11: 'sweet_ufs_init -> sweet_usb_probe',
    12: 'sweet_usb_probe returned',
    13: 'sweet_keys_init returned',
    14: 'sweet_touch_init returned',
    15: 'read CAP_EP*FFSZ',
    20: 'mt_start entry',
    21: 'kmem_alloc_contig',
    22: 'pmap_find_phys',
    23: 'mt_if_create',
    24: 'mt_hw_init returned',
    30: 'hw_init entry',
    31: 'pull-up off',
    32: 'IPPC DEV_RST_CTRL toggle',
    33: 'IPPC PW_CTRL2 (port enable)',
    34: 'IPPC U3_CTRL_0P',
    35: 'IPPC U2_CTRL_0P',
    36: 'interrupt status cleared',
    37: 'vendor csr init',
    38: 'DEVICE_CONF=0 + VBUS force',
    39: 'TXDEEMPH',
    40: 'USB3 off + HS enable',
    41: 'EP0 reset state',
    42: 'soft connect (D+ pull-up)',
    43: 'mtu3 poll thread entered',
    44: 'mtu3 first poll: a=EP0CSR b=COMMON_USB_INTR',
    45: 'mtu3 1000 polls: a=setups<<32|resets b=EP0CSR',
    46: 'usb snapshot: a=polls b=setups<<32|resets',
    47: 'usb snapshot: a=EP0CSR b=COMMON_USB_INTR<<32|DEV_LINK_INTR',
    48: 'usb snapshot: a=DEVICE_CONF b=POWER_MANAGEMENT<<32|speed',
    49: 'usb snapshot: a=LINK_STATE_MACHINE b=USB20_OPSTATE<<32|configured',
    50: 'bsd_init -> vfs_mountroot',
    51: 'root mounted',
    52: 'root mount FAILED (a=errno)',
    53: 'IOSecureBSDRoot done',
    54: 'VFS_ROOT (root vnode) ok',
    55: 'vfs_mountroot entry',
    56: 'mountroot hook returned (a=errno)',
    60: 'bsd_init -> load_init_program',
    61: 'load_init_program returned',
    62: 'load_init_program entry',
    63: 'init candidate tried (a=index, b=errno)',
    64: 'init exec failed, about to panic (a=index, b=errno)',
    65: 'load_init_program_at_path entry',
    86: 'display refresh: a=calls b=pushes',
    87: 'legacy display white probe',
    88: 'touch thread woke (a=delay seconds, b=SPI virtual address)',
    89: 'touch init snapshot (a=enabled|trace, b=status<<48|call<<32|stage)',
    90: 'console mapping: a=VA b=physical address',
    91: 'console PAR: a=first pixel b=last pixel',
    93: 'display: a=stride<<32|height b=pre-poll INTSTA',
    94: 'LK DSI: a=CON_CTRL b=TXRX_CTRL',
    95: 'LK DSI: a=CMDQ_SIZE b=CMDQ0',
    96: 'touch SPI6 probe (a=error/id, b=CFG1/CFG2)',
    97: 'touch down (a=finger/raw-x, b=raw-y)',
    98: 'touch up (a=finger/panel-x, b=panel-y)',
    99: 'kernel build ID: a=build b=source line',
    100: 'touch platform: a=CLK_CFG_7/peripheral gate b=SPI6 pinmux/drive',
    101: 'touch diagnostic scheduler hold: a=seconds',
    102: 'touch diagnostic scheduler hold ended: a=seconds',
    103: 'touch SPI timing: a=CFG0/CFG3 b=CMD/STATUS0',
    104: 'touch reset GPIO3: a=mode<<32|dir<<1|out before, b=after',
    105: 'usb diagnostic hold: a=seconds',
    106: 'usb diagnostic hold ended (USB snapshot follows)',
    110: 'touch sweep pre: a=CFG3/PAD_SEL b=STATUS0',
    111: 'touch sweep loopback: a=rx0-3<<32|err b=rx4-7<<32|match',
    112: 'touch sweep A: 4-byte address, CFG3 written 0',
    113: 'touch sweep B: 4-byte address, CFG3 kept',
    114: 'touch sweep C: 3-byte address, CFG3 kept',
    115: 'touch sweep D: PAD_SEL 0, CFG3 kept',
    116: 'touch sweep E: SAMPLE_SEL 1, CFG3 kept',
    117: 'touch sweep STATUS1 A<<32|B, C<<32|D',
    118: 'touch sweep: a=STATUS1 E b=CFG3/PAD_SEL final',
    119: 'touch sweep time ns: a=loopback b=baseline',
    120: 'touch pads: a=mode before<<32|after b=drive before<<32|after',
    122: 'touch reset pad loopback: a=DIN low<<1|high b=DOUT',
    123: 'touch baseline pads: a=idle<<32|seen b=STATUS1<<32|ns',
    124: 'touch loopback pads: a=idle<<32|seen b=STATUS1<<32|ns',
    130: 'touch bitbang rx (4-byte address)',
    131: 'touch bitbang rx (3-byte address)',
    132: 'touch bitbang idle: a=DIN<<32|mode b=mode readback',
    133: 'touch GPIO mode switch: a=before<<32|after b=DIR word',
    134: 'touch IRQ8 samples: a=high<<32|low b=mode reg',
    135: 'touch IES word: a=before<<32|after b=IOCFG_BM +0x110',
    136: 'touch pad PU/PD: a=+0x70 b=+0xA0',
    137: 'touch IRQ8 IES: a=before<<32|after b=0',
    138: 'touch IRQ8 before reset: a=high<<32|low b=0',
    139: 'touch chip ID after long reset',
    140: 'touch IRQ8 after reset: a=high<<32|low b=err',
    141: 'mt6373 enable: a=VRF18 val<<32|err b=VTP val<<32|err',
    142: 'mt6373 vosel: a=VRF18 val<<32|err b=VTP val<<32|err',
    145: 'mt6373 enable after reset: a=VRF18<<32|err b=VTP<<32|err',
    146: 'mt6373 vosel after reset: a=VRF18<<32|err b=VTP<<32|err',
    147: 'spmi info: a=apid_count<<32|init b=arb version',
    148: 'spmi lane sid5/0x1b: a=found<<40|apid<<20|owner<<16 b=map',
    149: 'spmi lane sid5/0x1d: a=found<<40|apid<<20|owner<<16 b=map',
    150: 'spmi control read sid0/0x1000: a=val<<32|err b=0',
    151: 'pmif regs: a=init_done<<32|inf_en b=arb_en<<32|cmdissue_en',
    153: 'pmif SWINF sta: a=before first read b=last read',
    154: 'touch IRQ8 probe: a=high<<32|low b=mode win before<<32|after',
    155: 'mt6373 vrf-only: a=VRF18 val<<32|old b=vosel val<<32|old',
    156: 'touch bitbang system reset 0x81',
    157: 'touch bitbang chip ID pass 1',
    158: 'touch bitbang chip ID pass 2',
    152: 'mt6373 vpower after: a=VRF vsel<<8|en b=VTP vsel<<8|en',
    173: 'mt6373 vpower before: a=VRF vsel<<8|VTP vsel b=VTP en<<8|VRF en',
    174: 'mt6373 VRF18 energise: a=reg<<32|sel b="ENRG"/"ENR>"',
    175: 'mt6373 VTP energise/ramp: a=reg<<32|sel b="ENRG"/"ENR>"/"KEEP"',
    159: 'mt6373 VRF18 enable: a=err<<32|readback b="VRFE"',
    143: 'mt6373 rails after power-on: a=VRF18 val<<32|err b=VTP val<<32|err',
    144: 'mt6373 rail writes: a=w_vtp<<32|w_vrf b=VTP_val<<8|VRF_val',
    160: 'touch power on entered',
    161: 'power on spmi init: a=rc<<32|init_done b=SWINF sta',
    162: 'power on rails before: a=VRF18<<32|err b=VTP<<32|err',
    163: 'power on VTP write: a=rc<<32|0x5654 b=VTP value before',
    164: 'power on VRF18 write: a=rc<<32|0x5652 b=VRF value before',
    165: 'power on rails after: a=VRF18<<32|err b=VTP<<32|err',
    166: 'power on reset released: a=dir<<32|din b=mode reg',
    167: 'system reset 0x81: a=err<<32|rx b=second rx',
    168: 'addr check sid0: a=0x4804<<32|err b=0x4808<<32|err',
    169: 'addr check sid0/0x4808: a=val<<32|err b=STA pre<<32|STA after clear',
    170: 'mt6373 read states: a=STA post<<32|STA after clear b=STA pre',
    171: 'spmi master: a=GRP_ID_EN b=MST_REQ_EN',
    172: 'fw ver 0x20000004: a=rx0-3 b=rx4-7',
    201: 'PMIF type3 audit: a=pass<<32|errors b=SEL3/SEL8/EN3/EN8/ID',
    202: 'SALIXP Controller Ready: a=ready b=timeout ms',
    203: 'SALIXP System Info: a=FW<<32|cfg b=signature<<8|type',
    204: 'SALIXP Sense On: a=SPI error b=command',
    205: 'touch cold-supply guard: a=errors b=SEL3/SEL8/EN3/EN8/ID',
    206: 'touch supply field: a=address<<32|error b=read error<<32|value',
    207: 'touch powered-supply guard: a=errors b=SEL3/SEL8/EN3/EN8/ID',
    208: 'touch reset released after supply check: a=error',
    194: 'VTP low-power off: a=VTP en<<8|vsel b="LPMO"',
    195: 'VTP mode write 0x1d23=1: a=err<<32 b="LPDO"',
    196: 'VTP mode after LP off: a=0x1e34<<8|0x1e35 b="MODE"',
    197: 'VTP off before mode change: a=err<<32 b="OFFW"',
    198: 'VTP relock: a=0x142a read<<8|0x1d23 read b="KEYL"',
    199: 'VTP unlock 0x142a=0x5543 (real this time): a=err<<32 b="MODO"',
    200: 'VTP update_bits clear LP: a=old<<8|new b="UPBT"',
    175: 'pad watch: a=seen<<32|samples b=STATUS1',
    176: 'rail vosel before: a=VRF18<<32|err b=VTP<<32|err',
    177: 'rail vosel after: a=VRF18<<32|err b=VTP<<32|err',
    178: 'chip id after rails: a=rx0-3<<32|err b=rx4-7',
    179: 'VTP enable/LP write: a=before<<32|want b=tag 0x5654',
    180: 'rail enable after: a=VRF18<<32|err b=VTP<<32|err',
    181: 'rail vosel final: a=VRF18<<32|err b=VTP<<32|err',
    182: 'VTP disabled for reprogramming: a=rc<<32|before b=0x4f4646',
    183: 'early rail hook entered: b=SPI virtual address',
    184: 'VTP VOSEL write: a=rc<<32|before b=0x5633',
    185: 'VRF18 VOSEL write: a=rc<<32|before b=0x5631',
    186: 'noop write VTP VOSEL: a=rc<<32|value b=0x4e4f4f50',
    187: 'noop write VRF18 VOSEL: a=rc<<32|value b=0x4e4f4f50',
    188: 'noop write VTP EN: a=rc<<32|value b=0x4e4f4f50',
    189: 'noop write VRF18 EN: a=rc<<32|value b=0x4e4f4f50',
    190: 'ramp VRF18 start: a=reg<<32|idx b=0x524d5030',
    191: 'ramp VRF18 done: a=reg<<32|idx b=0x524d5031',
    192: 'ramp VTP start: a=reg<<32|idx b=0x524d5030',
    193: 'ramp VTP done: a=reg<<32|idx b=0x524d5031',
    450: 'wireless diagnostic entry: a=ABI b=mode',
    451: 'wireless diagnostic skip: a=reason b=0',
    452: 'wireless mappings: a=AP|SPM mask b=0',
    453: 'wireless AP read intent: a=PA b=0',
    454: 'wireless AP read value: a=PA b=u32',
    455: 'wireless result: a=state|rc b=valid|blockers',
    456: 'wireless cleanup marker: a=0 b=0',
    457: 'wireless RC diagnostic entry: a=ABI b=mode',
    458: 'wireless RC mapping: a=0/1 b=0',
    459: 'wireless RC read intent: a=PA b=0',
    460: 'wireless RC read value: a=PA b=u32',
    461: 'wireless RC cleanup marker: a=0 b=0',
    464: 'wireless PMIF AP entry: a=ABI b=mode',
    465: 'wireless PMIF AP mappings: a=PMIF|MST mask b=0',
    466: 'wireless PMIF AP read intent: a=PA b=0',
    467: 'wireless PMIF AP read value: a=PA b=u32',
    468: 'wireless PMIF AP result: a=valid mask b=reason',
    469: 'wireless PMIF AP cleanup: a=unmapped mask b=0',
    470: 'PMIF probe UNVALIDATED entry: a=ABI b=mode',
    471: 'PMIF probe gate: a=reason b=0',
    472: 'PMIF probe mappings: a=PMIF|MST mask b=0',
    473: 'PMIF probe raw config: a=PA b=u32',
    474: 'PMIF probe write intent: a=PA b=value',
    475: 'PMIF probe write returned: a=PA b=value',
    476: 'PMIF probe RDATA intent: a=PA b=0',
    477: 'PMIF probe raw RDATA returned: a=PA b=u32',
    478: 'PMIF probe report: a=subtype b=value',
    479: 'PMIF probe cleanup: a=unmapped mask b=0',
    480: 'PMIF survey UNVALIDATED entry: a=ABI b=mode',
    481: 'PMIF survey gate: a=reason b=0',
    482: 'PMIF survey mappings: a=PMIF|MST mask b=0',
    483: 'PMIF survey raw config: a=PA b=u32',
    484: 'PMIF survey fixed SID4 target: a=index b=address16',
    485: 'PMIF survey write intent: a=PA b=value',
    486: 'PMIF survey write returned: a=PA b=value',
    487: 'PMIF survey RDATA intent: a=PA b=0',
    488: 'PMIF survey raw RDATA returned: a=PA b=u32',
    489: 'PMIF survey item report: a=index<<8|subtype b=value',
    490: 'PMIF survey session: a=completed<<32|result32 b=attempted count',
    491: 'PMIF survey cleanup: a=unmapped mask b=0',
    492: 'PMIF survey metadata: a=subtype b=value',
    493: 'Conninfra bring-up entry: a=ABI b=mode',
    494: 'Conninfra bring-up gate: a=reason b=0',
    495: 'Conninfra bring-up AP mappings: a=mask b=0',
    496: 'Conninfra bring-up PMIF config: a=PA b=value',
    497: 'Conninfra bring-up result: a=signed32 result b=step',
    498: 'Conninfra bring-up counts: a=reads<<32|writes b=PMIC writes<<32|IP',
    499: 'Conninfra bring-up cleanup: a=unmapped mask b=0',
    500: 'Conninfra bring-up step: a=step b=0',
    501: 'Conninfra bring-up read: a=PA or SID<<32|register b=value',
    502: 'Conninfra bring-up write intent: a=PA or SID<<32|register b=value',
    503: 'Conninfra bring-up write returned: a=PA or SID<<32|register b=value',
    504: 'Conninfra bring-up final: a=STA<<32|callback error b=failed address',
    505: 'Conninfra bring-up raw AP clock: a=PA b=value',
}


DISP_FIELDS = ('stage reached', 'width<<16|height', 'stride', 'clk gate0',
               'clk gate1', 'clk gate2', 'DSI mode', 'DSI PSCTRL',
               'DSI SIZE_CON', 'DSI VACT', 'DSI BUF_CON0', 'DSI INTSTA',
               'OVL_EN', 'OVL_L0_ADDR', 'OVL_L0_PITCH', 'fb phys')


WIRELESS_CODES = frozenset(range(450, 457))
WIRELESS_RC_CODES = frozenset(range(457, 462))
WIRELESS_RC_PA = 0x1c00d004
WIRELESS_PMIF_CODES = frozenset(range(464, 470))
WIRELESS_PMIF_PAS = {
    0x1c015000: 'PMIF_INIT_DONE',
    0x1c015024: 'PMIF_INF_EN',
    0x1c015150: 'PMIF_ARB_EN',
    0x1c0153b8: 'PMIF_CMDISSUE_EN',
    0x1c0158a8: 'PMIF_SWINF2_STA',
    0x1c801004: 'MST_GRP_ID_EN',
    0x1c801008: 'MST_OP_ST_STA',
    0x1c801010: 'MST_REQ_EN',
    0x1c8010fc: 'MST_DBG',
    0x1c0159b0: 'MPU_ALL_RGN_EN',
}
PMIF_PROBE_CODES = frozenset(range(470, 480))
PMIF_SURVEY_CODES = frozenset(range(480, 493))
PMIF_SURVEY_TARGETS = (0x1bcd, 0x1f2c, 0x1bd1, 0x1d07, 0x1b3f, 0x1d0b)
# This is the frozen 2607 observation baseline, not a ready/permission test.
PMIF_PROBE_BASELINE = (
    (0x1c015000, 0x1), (0x1c015024, 0x1fbfff),
    (0x1c015150, 0x1ebfff), (0x1c0153b8, 0x1),
    (0x1c0158a8, 0x8441), (0x1c801004, 0x0),
    (0x1c801008, 0x0), (0x1c801010, 0x1),
    (0x1c8010fc, 0x100018), (0x1c0159b0, 0xfdffffff),
)
WIRELESS_PAS = {
    0x1c001e04: 'PWR_CON',
    0x10001c9c: 'RX_PROTECT',
    0x10001c5c: 'TX_PROTECT',
}
WIRELESS_STATES = {
    0: 'invalid',
    1: 'read-error',
    2: 'host-gates-blocked',
    3: 'host-gates-open',
}


def _s32(value):
    """Render the low half of a marker's uint32 return code as signed."""
    return value - (1 << 32) if value & 0x80000000 else value


def _wireless_pa(value):
    label = WIRELESS_PAS.get(value)
    if label is None:
        return f'PA 0x{value:x} (outside allowlist)'
    return f'PA 0x{value:x} ({label})'


def _wireless_blockers(pwr, rx, tx):
    """Recompute the six AP blockers using mt6983_conninfra_capture's bits."""
    blockers = 0
    if pwr & 0xc000000c != 0xc000000c:
        blockers |= 1
    if not pwr & 1:
        blockers |= 2
    if pwr & 2:
        blockers |= 4
    if pwr & 0x10:
        blockers |= 8
    if rx & 1:
        blockers |= 0x10
    if tx & 0x1000:
        blockers |= 0x20
    return blockers


def decode_wireless(records):
    """Decode the read-only MT6983 AP wireless marker protocol.

    Marker 450 is an entry point, not a completion record.  Only marker 455
    reports the C capture result; even a ``host-gates-open`` result is scoped
    to three AP registers and never implies firmware or radio readiness.
    """
    wireless = [(index, code, pad, a, b) for index, (code, pad, a, b)
                in enumerate(records) if code in WIRELESS_CODES]
    if not wireless:
        return []

    lines = ['# wireless AP-only diagnostic (firmware=unprobed)']
    entries = [(i, a, b) for i, code, _pad, a, b in wireless if code == 450]
    if len(entries) != 1 or wireless[0][1] != 450:
        lines.append('wireless diagnostic incomplete: missing, repeated or out-of-order entry; '
                     'ABI context unavailable, remaining fields left raw')
        return lines
    index, abi, mode = entries[0]
    if abi != 1:
        lines.append(f'wireless diagnostic incomplete: unsupported ABI {abi} (expected 1); '
                     'remaining fields left raw')
        return lines
    lines.append(f'wireless entry mark[{index}]: ABI 1, mode={mode}; entry does not establish completion')
    codes = [code for _i, code, _pad, _a, _b in wireless]
    problems = []
    if any(pad for _i, _code, pad, _a, _b in wireless):
        problems.append('nonzero AP wireless record padding')
    results = []
    masks = []
    read_values = []
    read_intents = []
    for index, code, pad, a, b in wireless[1:]:
        if pad:
            problems.append('nonzero AP wireless record padding')
        if code == 451:
            name = {1: 'unsupported-mode', 2: 'unsupported-board'}.get(a, f'unknown-reason-{a}')
            lines.append(f'wireless skipped mark[{index}]: {name}')
            if b or (a == 1 and mode == 1) or (a == 2 and mode != 1) or a not in (1, 2):
                problems.append('inconsistent skip reason/reserved field')
        elif code == 452:
            names = '+'.join(name for bit, name in ((1, 'AP'), (2, 'SPM')) if a & bit) or 'none'
            lines.append(f'wireless mappings mark[{index}]: {names}, mask=0x{a:x}')
            masks.append(a)
            if a & ~3 or b:
                problems.append('invalid mapping mask/reserved field')
        elif code in (453, 454):
            if code == 453:
                lines.append(f'wireless read intent mark[{index}]: {_wireless_pa(a)}')
                read_intents.append(a)
                if b:
                    problems.append('nonzero read-intent reserved field')
            else:
                lines.append(f'wireless read value mark[{index}]: {_wireless_pa(a)} = 0x{b:08x}')
                read_values.append((a, b))
                if b > 0xffffffff:
                    problems.append('read value exceeds u32')
            if a not in WIRELESS_PAS:
                problems.append('read address outside AP allowlist')
        elif code == 455:
            state, rc = a >> 32, _s32(a & 0xffffffff)
            valid, blockers = b >> 32, b & 0xffffffff
            name = WIRELESS_STATES.get(state, f'unknown-state-{state}')
            lines.append(f'wireless reported result mark[{index}]: state={name} ({state}), '
                         f'rc={rc}, valid=0x{valid:x}, blockers=0x{blockers:x}; firmware=unprobed')
            results.append((state, rc, valid, blockers))
            if state not in WIRELESS_STATES or valid & ~7 or blockers & ~0x3f:
                problems.append('unknown state/valid/blocker bits')
        elif code == 456:
            lines.append(f'wireless cleanup mark[{index}]: observed')
            if a or b:
                problems.append('nonzero cleanup reserved fields')

    if codes == [450, 451] and not problems:
        lines.append('wireless diagnostic skipped; capture not performed; firmware=unprobed')
        return lines
    if mode != 1:
        problems.append('unsupported mode cannot establish an AP capture')
    if len(masks) == 1 and masks[0] != 3:
        lines.append('wireless mapping failed; capture not performed; firmware=unprobed')
        if codes != [450, 452, 456]:
            problems.append('incomplete or inconsistent mapping-failure sequence')
        elif not problems:
            return lines
    if not results:
        problems.append('no result/completion marker')
    elif len(results) != 1:
        problems.append('repeated result markers')
    if not codes or codes[-1] != 456:
        problems.append('cleanup marker is absent or out of order')
    expected = [450, 452, 453, 454, 453, 454, 453, 454, 455, 456]
    if codes == expected and masks == [3] and len(results) == 1:
        addresses = list(WIRELESS_PAS)
        matching_addresses = (read_intents == addresses and
                              [pa for pa, _value in read_values] == addresses)
        if not matching_addresses:
            problems.append('read intent/value addresses do not match the three-register sequence')
        state, rc, valid, blockers = results[0]
        if rc != 0 or valid != 7 or state not in (2, 3) or ((state == 3) != (blockers == 0)):
            problems.append('inconsistent completed AP result')
        if matching_addresses and all(value <= 0xffffffff for _pa, value in read_values):
            recomputed = _wireless_blockers(*(value for _pa, value in read_values))
            lines.append(f'wireless raw AP values recompute blockers=0x{recomputed:x}')
            if recomputed != blockers:
                problems.append(f'raw AP blockers=0x{recomputed:x} contradict reported blockers=0x{blockers:x}')
        if not problems:
            lines.append('wireless read-only AP snapshot complete; firmware=unprobed; '
                         'CONN off-domain clocks and radios remain unverified')
            return lines
    elif results and results[0][0] == 1:
        lines.append('wireless AP read failed; capture is partial; firmware=unprobed')
        problems.append('read-error result does not establish a complete AP snapshot')
    else:
        problems.append('incomplete or inconsistent AP marker sequence')
    lines.append('wireless diagnostic incomplete/unverified: ' + '; '.join(dict.fromkeys(problems)))
    return lines


def decode_wireless_rc(records):
    """Validate the independent AP RC selector read protocol (ABI 1).

    Only a complete, ordered, single read with cleanup permits interpreting
    bit0. This source-backed selector is not a measurement of clock frequency,
    supplies, firmware state or ownership. The older AP protocol is unchanged.
    """
    rc = [(index, code, pad, a, b) for index, (code, pad, a, b)
          in enumerate(records) if code in WIRELESS_RC_CODES]
    if not rc:
        return []

    lines = ['# wireless RC selector diagnostic (frequency/rails/firmware/ownership=unverified)']
    entries = [(i, a, b) for i, code, _pad, a, b in rc if code == 457]
    if len(entries) != 1 or rc[0][1] != 457:
        lines.append('wireless RC diagnostic incomplete/unverified: missing, repeated or '
                     'out-of-order entry; ABI context unavailable, remaining fields left raw')
        return lines
    index, abi, mode = entries[0]
    if abi != 1:
        lines.append(f'wireless RC diagnostic incomplete/unverified: unsupported ABI {abi} '
                     '(expected 1); remaining fields left raw')
        return lines
    lines.append(f'wireless RC entry mark[{index}]: ABI 1, mode={mode}; '
                 'entry does not establish completion')

    problems = []
    codes = [code for _i, code, _pad, _a, _b in rc]
    if any(pad for _i, _code, pad, _a, _b in rc):
        problems.append('nonzero RC record padding')
    ap_indices = [i for i, (code, _pad, _a, _b) in enumerate(records)
                  if code in WIRELESS_CODES]
    if ap_indices and index <= max(ap_indices):
        problems.append('RC markers must follow the AP diagnostic markers')
    if mode == 0:
        problems.append('disabled RC mode must not emit RC markers')

    mappings = []
    values = []
    for index, code, _pad, a, b in rc[1:]:
        if code == 458:
            lines.append(f'wireless RC mapping mark[{index}]: mapped={a}')
            mappings.append(a)
            if a not in (0, 1) or b:
                problems.append('invalid RC mapping flag/reserved field')
        elif code == 459:
            lines.append(f'wireless RC read intent mark[{index}]: PA 0x{a:x}')
            if a != WIRELESS_RC_PA:
                problems.append('RC read address outside single-register allowlist')
            if b:
                problems.append('nonzero RC read-intent reserved field')
        elif code == 460:
            lines.append(f'wireless RC read value mark[{index}]: PA 0x{a:x} = 0x{b:08x}')
            values.append(b)
            if a != WIRELESS_RC_PA:
                problems.append('RC read address outside single-register allowlist')
            if not 0 <= b <= 0xffffffff:
                problems.append('RC read value exceeds u32')
        elif code == 461:
            lines.append(f'wireless RC cleanup mark[{index}]: observed')
            if a or b:
                problems.append('nonzero RC cleanup reserved fields')

    if codes[-1] != 461:
        problems.append('RC cleanup marker is absent or out of order')
    if mode not in (0, 1) and codes == [457, 461] and not problems:
        lines.append('wireless RC diagnostic skipped: unsupported mode; read not performed')
        return lines
    if mode != 1:
        problems.append('unsupported RC mode cannot establish a selector read')
    elif codes == [457, 458, 461] and mappings == [0] and not problems:
        lines.append('wireless RC mapping failed; read not performed')
        return lines
    elif codes == [457, 458, 459, 460, 461] and mappings == [1] and not problems:
        bit = values[0] & 1
        branch = 'RC' if bit else 'legacy'
        lines.append(f'wireless RC selector read complete: bit0={bit}, '
                     f'current source-backed {branch} branch')
        lines.append('wireless RC selector does not establish 26/52MHz frequency, '
                     'rail state, firmware state or ownership')
        lines.append('wireless RC completion does not validate the AP diagnostic')
        return lines
    else:
        problems.append('incomplete, repeated or inconsistent RC marker sequence')
    lines.append('wireless RC diagnostic incomplete/unverified: ' +
                 '; '.join(dict.fromkeys(problems)))
    return lines



def decode_wireless_pmif(records):
    """Validate only the passive AP snapshot ABI; never attest a PMIC read."""
    observed = [(i, code, pad, a, b) for i, (code, pad, a, b)
                in enumerate(records) if code in WIRELESS_PMIF_CODES]
    if not observed:
        return []
    lines = ['# wireless PMIF AP raw snapshot (ownership/permission/PMIC=unverified)']
    entries = [r for r in observed if r[1] == 464]
    if len(entries) != 1 or observed[0][1] != 464:
        return lines + ['wireless PMIF diagnostic incomplete/unverified: '
                        'missing, repeated or out-of-order entry; remaining fields left raw']
    first, _code, _pad, abi, mode = entries[0]
    if abi != 1:
        return lines + [f'wireless PMIF diagnostic incomplete/unverified: unsupported ABI {abi}; '
                        'remaining fields left raw']
    lines.append(f'wireless PMIF entry mark[{first}]: ABI 1, mode={mode}')
    problems = []
    if any(pad for _i, _code, pad, _a, _b in observed):
        problems.append('nonzero PMIF record padding')
    # This entry is reachable only after the original exact-board AP capture.
    ap_lines = decode_wireless(records)
    if not any(line.startswith('wireless read-only AP snapshot complete;') for line in ap_lines):
        problems.append('complete preceding AP diagnostic is absent')
    previous = [i for i, (code, _pad, _a, _b) in enumerate(records)
                if code in WIRELESS_CODES or code in WIRELESS_RC_CODES]
    if previous and first <= max(previous):
        problems.append('PMIF markers must follow all AP/RC markers')
    rc_records = [(i, code, pad, a, b) for i, (code, pad, a, b)
                  in enumerate(records) if code in WIRELESS_RC_CODES]
    if rc_records:
        if rc_records[-1][1] != 461:
            problems.append('preceding RC marker sequence has no terminal cleanup')
        elif any('incomplete/unverified' in line for line in decode_wireless_rc(records)):
            problems.append('preceding RC marker sequence is incomplete/unverified')

    codes = [code for _i, code, _pad, _a, _b in observed]
    maps, results, cleanups, intents, values = [], [], [], [], []
    for i, code, _pad, a, b in observed[1:]:
        if code == 465:
            maps.append(a)
            lines.append(f'wireless PMIF mappings mark[{i}]: mask=0x{a:x}')
            if a not in (0, 1, 2, 3) or b:
                problems.append('invalid mapping mask/reserved field')
        elif code in (466, 467):
            if a not in WIRELESS_PMIF_PAS:
                problems.append('address outside passive AP allowlist')
            name = WIRELESS_PMIF_PAS.get(a, 'unknown')
            if code == 466:
                intents.append(a)
                lines.append(f'wireless PMIF read intent mark[{i}]: PA 0x{a:x} ({name})')
                if b:
                    problems.append('nonzero read-intent reserved field')
            else:
                values.append((a, b))
                lines.append(f'wireless PMIF raw value mark[{i}]: PA 0x{a:x} ({name}) = 0x{b:08x}')
                if not 0 <= b <= 0xffffffff:
                    problems.append('read value exceeds u32')
        elif code == 468:
            results.append((a, b))
            lines.append(f'wireless PMIF result mark[{i}]: valid=0x{a:x}, reason={b}')
        elif code == 469:
            cleanups.append((a, b))
            lines.append(f'wireless PMIF cleanup mark[{i}]: unmapped=0x{a:x}')
            if a not in (0, 1, 2, 3) or b:
                problems.append('invalid cleanup mask/reserved field')
    if mode not in (0, 1) and codes == [464, 468, 469] and results == [(0, 1)] and cleanups == [(0, 0)] and not problems:
        return lines + ['wireless PMIF diagnostic skipped: unsupported mode; no AP access']
    if mode != 1:
        problems.append('disabled/unsupported mode cannot establish a snapshot')
    if codes == [464, 465, 468, 469] and len(maps) == 1 and maps[0] in (0, 1, 2) and results == [(0, 2)] and cleanups == [(maps[0], 0)] and not problems:
        return lines + ['wireless PMIF mapping failed; no register read performed']
    expected = [464, 465] + [466, 467] * len(WIRELESS_PMIF_PAS) + [468, 469]
    addresses = list(WIRELESS_PMIF_PAS)
    if (codes == expected and maps == [3] and results == [(0x3ff, 0)] and
            cleanups == [(3, 0)] and intents == addresses and
            [a for a, _b in values] == addresses and not problems):
        status = dict(values)[0x1c0158a8]
        lines.append(f'wireless PMIF raw STA: fsm={(status >> 1) & 7}, '
                     f'vendor err18={(status >> 18) & 1}; error attribution unverified')
        lines.append('wireless PMIF AP snapshot complete; sequential raw values only; '
                     'no PMIC command issued')
        lines.append('PMIF snapshot does not establish ready/owned, target permission, '
                     'PMIC data, voltage/frequency or WLAN/Bluetooth operation')
        return lines
    problems.append('incomplete, repeated or inconsistent ten-register sequence/result/cleanup')
    return lines + ['wireless PMIF diagnostic incomplete/unverified: ' +
                    '; '.join(dict.fromkeys(problems))]


def decode_pmif_probe(records):
    """Check the one-shot ABI ledger; never certify target data or ownership."""
    observed = [(i, code, pad, a, b) for i, (code, pad, a, b)
                in enumerate(records) if code in PMIF_PROBE_CODES]
    if not observed:
        return []
    lines = ['# PMIF probe UNVALIDATED (permission/ownership/PMIC data unknown)']
    problems = []

    def reject(message):
        return lines + ['PMIF probe incomplete/unverified: ' + message +
                        '; all observations remain UNVALIDATED']

    entries = [r for r in observed if r[1] == 470]
    if len(entries) != 1 or observed[0][1] != 470:
        return reject('missing, repeated or out-of-order entry')
    _i, _code, _pad, abi, mode = entries[0]
    if abi != 1:
        return reject(f'unsupported ABI {abi}')
    if any(pad for _i, _code, pad, _a, _b in observed):
        return reject('nonzero probe record padding')
    if not 0 < mode <= 0xffffffff:
        return reject('disabled or oversized mode')
    rows = [(code, a, b) for _i, code, _pad, a, b in observed]
    lines.append(f'PMIF probe entry: ABI 1, mode={mode}; UNVALIDATED')
    gates = [r for r in rows if r[0] == 471]
    if gates:
        if len(gates) != 1 or gates[0][2] or gates[0][1] not in range(1, 7):
            return reject('invalid or repeated gate')
        reason = gates[0][1]
        if reason <= 4:
            expected = [(470, 1, mode), (471, reason, 0), (479, 0, 0)]
            if rows != expected or (reason == 1) != (mode != 1):
                return reject('inconsistent early gate/mode/cleanup')
        elif reason == 5:
            if (mode != 1 or len(rows) != 4 or rows[1][0] != 472 or
                    rows[1][1] not in (0, 1, 2) or rows[1][2] or
                    rows[2:] != [(471, 5, 0), (479, rows[1][1], 0)]):
                return reject('inconsistent mapping failure')
        else:
            configs = rows[2:12]
            if (mode != 1 or rows[:2] != [(470, 1, 1), (472, 3, 0)] or
                    len(rows) != 14 or rows[12:] != [(471, 6, 0), (479, 3, 0)] or
                    [r[:2] for r in configs] != [(473, pa) for pa, _v in PMIF_PROBE_BASELINE] or
                    any(not 0 <= r[2] <= 0xffffffff for r in configs) or
                    [r[2] for r in configs] == [v for _pa, v in PMIF_PROBE_BASELINE]):
                return reject('inconsistent configuration gate')
        lines.append(f'PMIF probe gated before any command: reason={reason}; UNVALIDATED')
        return lines

    if mode != 1 or rows[:2] != [(470, 1, 1), (472, 3, 0)]:
        return reject('core path requires mode1 and both mappings')
    expected_config = [(473, pa, value) for pa, value in PMIF_PROBE_BASELINE]
    if rows[2:12] != expected_config:
        return reject('ten ordered config words do not match frozen 2607 baseline')
    if len(rows) < 21 or rows[-1] != (479, 3, 0):
        return reject('missing complete report or cleanup')
    report = rows[-9:-1]
    if [r[:2] for r in report] != [(478, i) for i in range(8)]:
        return reject('report subtypes must be exactly 0..7 in order')
    values = [r[2] for r in report]
    if any(not 0 <= values[i] <= 0xffffffff for i in (0, 1, 2, 3, 4, 6)):
        return reject('report scalar exceeds u32')
    if not 0 <= values[5] <= 0xffffffffffffffff:
        return reject('poll counter exceeds u64')
    if values[7] not in (0, 0x1c0158a8, 0x1c015880, 0x1c015894, 0x1c0158a4):
        return reject('failed address outside exact transaction allowlist')
    result = values[0] if values[0] < 0x80000000 else values[0] - 0x100000000
    raw_error = values[6] if values[6] < 0x80000000 else values[6] - 0x100000000
    flags = values[1]
    if result not in (1, -1, -2, -3, -4, -5, -6, -7):
        return reject('unknown result')
    if result == -2:
        return reject('REUSED is a call return, never a fresh session result')
    if flags & ~0x7ffffff or not flags & (1 << 24):
        return reject('unknown flags or unconsumed session')
    slots = [(flags >> shift) & 15 for shift in (0, 4, 8, 12, 16, 20)]
    if any(slot not in (0, 3, 7, 15) for slot in slots):
        return reject('inconsistent attempted/returned/io_ok/timely flags')
    initial, response, final, rdata, acc, clear = slots
    time_valid = bool(flags & (1 << 25))
    was_observed = bool(flags & (1 << 26))
    wait_polls, final_polls = values[5] >> 32, values[5] & 0xffffffff
    if wait_polls > 256 or final_polls > 256:
        problems.append('poll count exceeds bounded core limit')
    if (result == 1) != was_observed:
        problems.append('OBSERVED flag/result disagree')
    if (result == -3) != (raw_error != 0):
        problems.append('callback error/result disagree')
    if any(slots) and not time_valid:
        problems.append('IO samples require initialized time source')
    if any(slot == 0 and value for slot, value in
           zip((initial, response, final), values[2:5])):
        problems.append('unattempted STA slot has nonzero raw value')

    events = rows[12:-9]
    # The wrapper records an intent and return around each completed callback.
    # A hung callback can leave a partial ledger, but cannot produce REPORT.
    template = [(474, 0x1c015880, 0xc90007f4),
                (475, 0x1c015880, 0xc90007f4),
                (476, 0x1c015894, 0), (477, 0x1c015894, None),
                (474, 0x1c0158a4, 1), (475, 0x1c0158a4, 1)]
    if (len(events) not in (0, 2, 4, 6) or any(
            code != want[0] or address != want[1] or
            (want[2] is not None and value != want[2]) or
            not 0 <= value <= 0xffffffff
            for (code, address, value), want in zip(events, template))):
        return reject('unexpected command/RDATA/clear sequence or value')
    if bool(acc) != (len(events) >= 2) or bool(clear) != (len(events) == 6):
        problems.append('write flags disagree with intent/return records')
    if bool(rdata) != (len(events) >= 4) or rdata not in (0, 7, 15):
        problems.append('RDATA flags disagree with returned raw observation')
    if (wait_polls and acc != 15 or response and not wait_polls or
            acc == 15 and not wait_polls):
        problems.append('response polls/flags require timely ACC')
    if (final_polls and clear != 15 or final and not final_polls or
            clear == 15 and not final_polls):
        problems.append('final polls/flags require timely clear')

    def idle(status):
        forbidden = (7 << 1) | (1 << 18) | (1 << 17) | (15 << 11) | (1 << 5) | (1 << 4)
        return not status & forbidden and status & 0x41 == 0x41 and bool(status & (15 << 7))

    def response_state(status):
        return (status >> 1) & 7 == 6 and not status & (1 << 18) and status & 1

    if acc and (initial != 15 or not idle(values[2])):
        problems.append('ACC requires timely conservative initial idle sample')
    if rdata and (acc != 15 or response != 15 or not response_state(values[3])):
        problems.append('RDATA requires timely raw response FSM6/err0/en1')
    if clear and rdata != 15:
        problems.append('clear requires timely RDATA callback')
    if result == 1 and (flags != 0x7ffffff or len(events) != 6 or
                        not wait_polls or not final_polls or not idle(values[4]) or
                        raw_error or values[7]):
        problems.append('OBSERVED requires full timely ledger and final idle')
    if (result != 1 and slots == [15] * 6 and len(events) == 6 and
            wait_polls and final_polls and idle(values[2]) and
            response_state(values[3]) and idle(values[4])):
        problems.append('failure contradicts complete timely raw handshake')
    if result == -1 and (slots != [0] * 6 or time_valid or events or
                         wait_polls or final_polls or values[7]):
        problems.append('argument refusal contradicts consumed ledger')
    if result == -6 and (initial != 15 or idle(values[2]) or events or
                         response or final or rdata or wait_polls or final_polls or
                         values[7] != 0x1c0158a8):
        problems.append('initial-state refusal contradicts ledger')
    if result == -7 and (values[7] != 0x1c0158a8 or not (
            response == 15 and not rdata and
            (values[3] & (1 << 18) or not values[3] & 1) or
            final == 15 and clear == 15 and
            (values[4] & (1 << 18) or not values[4] & 1 or
             (values[4] & 14 == 0 and not idle(values[4]))))):
        problems.append('protocol failure contradicts sampled status')
    if problems:
        return reject('; '.join(dict.fromkeys(problems)))
    lines.append(f'PMIF probe report: result={result}, flags=0x{flags:x}, '
                 f'wait_polls={wait_polls}, final_polls={final_polls}, '
                 f'callback_error={raw_error}, failed_PA=0x{values[7]:x}; UNVALIDATED')
    for name, slot, value in zip(('initial', 'response', 'final'), slots, values[2:5]):
        lines.append(f'PMIF probe raw {name} STA=0x{value:08x}, '
                     f'flags=0x{slot:x}; UNVALIDATED')
    if rdata:
        word = events[3][2]
        lines.append(f'PMIF probe raw RDATA callback word=0x{word:08x}, '
                     f'low_byte=0x{word & 255:02x}, timely={int(rdata == 15)}; UNVALIDATED')
    if result == 1:
        lines.append('PMIF probe raw handshake OBSERVED; UNVALIDATED; '
                     'not valid PMIC data, permission, frequency or radio readiness')
    else:
        lines.append('PMIF probe stopped; boot attempt consumed; UNVALIDATED; '
                     'no retry or data validity inferred')
    return lines


def _pmif_survey_item(index, rows):
    """Validate one fixed-target raw ledger, without certifying PMIC data."""
    if len(rows) < 9 or rows[0] != (484, index, PMIF_SURVEY_TARGETS[index]):
        raise ValueError('missing or inconsistent fixed SID4 target')
    reports = rows[-8:]
    if [r[:2] for r in reports] != [(489, index << 8 | sub) for sub in range(8)]:
        raise ValueError('item report must contain ordered index/subtypes 0..7')
    values = [r[2] for r in reports]
    if any(not 0 <= values[i] <= 0xffffffff for i in (0, 1, 2, 3, 4, 6)):
        raise ValueError('item report scalar exceeds u32')
    if not 0 <= values[5] <= 0xffffffffffffffff:
        raise ValueError('item polls exceed u64')
    if values[7] not in (0, 0x1c0158a8, 0x1c015880, 0x1c015894, 0x1c0158a4):
        raise ValueError('item failed address outside transaction allowlist')
    result, raw_error = _s32(values[0]), _s32(values[6])
    flags = values[1]
    if result not in (1, -3, -4, -5, -6, -7):
        raise ValueError('unknown or impossible fresh item result')
    if flags & ~0x7ffffff or flags & 0x3000000 != 0x3000000:
        raise ValueError('item needs consumed session and initialized time')
    slots = [(flags >> shift) & 15 for shift in (0, 4, 8, 12, 16, 20)]
    if any(slot not in (0, 3, 7, 15) for slot in slots):
        raise ValueError('inconsistent item attempted/returned/io_ok/timely flags')
    initial, response, final, rdata, acc, clear = slots
    wait, final_polls = values[5] >> 32, values[5] & 0xffffffff
    if wait > 256 or final_polls > 256:
        raise ValueError('item exceeds 256-poll phase limit')
    if (result == 1) != bool(flags & 0x4000000):
        raise ValueError('item OBSERVED flag/result disagree')
    if (result == -3) != bool(raw_error):
        raise ValueError('item callback error/result disagree')
    if any(slot == 0 and value for slot, value in zip(slots[:3], values[2:5])):
        raise ValueError('unattempted item STA has nonzero raw value')
    if initial == 3 and values[2]:
        raise ValueError('failed first initial callback cannot retain an old word')
    if any(slot == 3 for slot in slots) and result != -3:
        raise ValueError('failed IO flags need callback-error result')

    events = rows[1:-8]
    command = 0xc4000000 | PMIF_SURVEY_TARGETS[index]
    template = [(485, 0x1c015880, command), (486, 0x1c015880, command),
                (487, 0x1c015894, 0), (488, 0x1c015894, None),
                (485, 0x1c0158a4, 1), (486, 0x1c0158a4, 1)]
    if len(events) not in (0, 2, 4, 6) or any(
            code != want[0] or pa != want[1] or
            (want[2] is not None and value != want[2]) or not 0 <= value <= 0xffffffff
            for (code, pa, value), want in zip(events, template)):
        raise ValueError('unexpected item command/RDATA/clear sequence or value')
    if bool(acc) != (len(events) >= 2) or bool(clear) != (len(events) == 6):
        raise ValueError('item write flags disagree with callback records')
    if bool(rdata) != (len(events) >= 4) or rdata not in (0, 7, 15):
        raise ValueError('item RDATA flags disagree with returned raw observation')
    if wait and acc != 15 or response and not wait or acc == 15 and not wait:
        raise ValueError('item response polls require timely ACC')
    if final_polls and clear != 15 or final and not final_polls or clear == 15 and not final_polls:
        raise ValueError('item final polls require timely clear')

    def idle(status):
        forbidden = 14 | (1 << 18) | (1 << 17) | (15 << 11) | 0x30
        return not status & forbidden and status & 0x41 == 0x41 and bool(status & 0x780)

    def response_state(status):
        return status & 14 == 12 and not status & (1 << 18) and bool(status & 1)

    if acc and (initial != 15 or not idle(values[2])):
        raise ValueError('item ACC needs timely healthy initial sample')
    if rdata and (response != 15 or not response_state(values[3])):
        raise ValueError('item RDATA needs timely FSM6/err0/en1 response')
    if clear and rdata != 15:
        raise ValueError('item clear needs timely RDATA')
    healthy_complete = (slots == [15] * 6 and len(events) == 6 and wait and
                        final_polls and idle(values[2]) and response_state(values[3]) and
                        idle(values[4]))
    if result == 1 and (flags != 0x7ffffff or not healthy_complete or raw_error or values[7]):
        raise ValueError('OBSERVED item needs complete healthy raw handshake')
    if result != 1 and healthy_complete:
        raise ValueError('failed item contradicts complete healthy handshake')
    if result == -6 and (initial != 15 or idle(values[2]) or any(slots[1:]) or
                         wait or final_polls or events or values[7] != 0x1c0158a8):
        raise ValueError('item initial refusal contradicts sampled status')
    if result == -7 and (values[7] != 0x1c0158a8 or not (
            response == 15 and not rdata and
            (values[3] & (1 << 18) or not values[3] & 1) or
            final == 15 and clear == 15 and
            (values[4] & (1 << 18) or not values[4] & 1 or
             (values[4] & 14 == 0 and not idle(values[4]))))):
        raise ValueError('item protocol refusal contradicts sampled status')
    if result != -7 and (
            response == 15 and (values[3] & (1 << 18) or not values[3] & 1) or
            final == 15 and (values[4] & (1 << 18) or not values[4] & 1 or
                             (values[4] & 14 == 0 and not idle(values[4])))):
        raise ValueError('sampled item protocol error cannot be another result')
    return dict(index=index, result=result, flags=flags, slots=slots,
                status=values[2:5], wait=wait, final_polls=final_polls,
                raw_error=raw_error, failed=values[7],
                word=events[3][2] if rdata else None,
                idle=idle, response_state=response_state)


def decode_pmif_survey(records):
    """Validate one boot-long six-target survey and its sticky terminal ledger."""
    observed = [(code, pad, a, b) for code, pad, a, b in records
                if code in PMIF_SURVEY_CODES]
    if not observed:
        return []
    lines = ['# PMIF survey UNVALIDATED (ownership/permission/PMIC data unknown)']

    def reject(message):
        return lines + ['PMIF survey incomplete/unverified: ' + message +
                        '; all observations remain UNVALIDATED']

    if any(pad for _c, pad, _a, _b in observed):
        return reject('nonzero survey record padding')
    rows = [(c, a, b) for c, _p, a, b in observed]
    if rows[0][0] != 480 or sum(c == 480 for c, a, b in rows) != 1:
        return reject('missing, repeated or out-of-order entry')
    _, abi, mode = rows[0]
    if abi != 1 or not 0 < mode <= 0xffffffff:
        return reject('unsupported ABI or disabled/oversized mode')
    gates = [r for r in rows if r[0] == 481]
    if gates:
        if len(gates) != 1 or gates[0][1] not in range(1, 8) or gates[0][2]:
            return reject('invalid or repeated gate')
        reason = gates[0][1]
        if reason in (1, 2, 3, 4, 7):
            if (rows != [(480, 1, mode), (481, reason, 0), (491, 0, 0)] or
                    (reason == 1) != (mode != 1)):
                return reject('inconsistent early gate/mode/cleanup')
        elif reason == 5:
            if (mode != 1 or len(rows) != 4 or rows[1][0] != 482 or
                    rows[1][1] not in (0, 1, 2) or rows[1][2] or
                    rows[2:] != [(481, 5, 0), (491, rows[1][1], 0)]):
                return reject('inconsistent mapping failure')
        else:
            configs = rows[2:12]
            if (mode != 1 or rows[:2] != [(480, 1, 1), (482, 3, 0)] or
                    len(rows) != 14 or rows[12:] != [(481, 6, 0), (491, 3, 0)] or
                    [r[:2] for r in configs] != [(483, pa) for pa, v in PMIF_PROBE_BASELINE] or
                    any(not 0 <= r[2] <= 0xffffffff for r in configs) or
                    [r[2] for r in configs] == [v for pa, v in PMIF_PROBE_BASELINE]):
                return reject('inconsistent configuration gate')
        return lines + [f'PMIF survey gated before any target: reason={reason}; UNVALIDATED']

    if mode != 1 or rows[:2] != [(480, 1, 1), (482, 3, 0)]:
        return reject('core path requires mode1 and both mappings')
    if rows[2:12] != [(483, pa, v) for pa, v in PMIF_PROBE_BASELINE]:
        return reject('ten ordered config words differ from frozen2607 baseline')
    if len(rows) < 17 or rows[-1] != (491, 3, 0) or rows[-5][0] != 490:
        return reject('missing terminal session/metadata/cleanup')
    if [r[:2] for r in rows[-4:-1]] != [(492, i) for i in range(3)]:
        return reject('metadata must contain ordered subtypes0..2')
    packed, attempted = rows[-5][1:]
    meta, raw_error, failed = [r[2] for r in rows[-4:-1]]
    if not 0 <= packed <= 0xffffffffffffffff or not 0 <= attempted <= 6:
        return reject('session scalar width/count invalid')
    if not 0 <= meta <= 0xffffffffffffffff or not 0 <= raw_error <= 0xffffffff:
        return reject('metadata scalar width invalid')
    completed, result = packed >> 32, _s32(packed & 0xffffffff)
    failed_index, stage = _s32(meta >> 32), meta & 0xffffffff
    raw_error = _s32(raw_error)
    if completed > attempted or result not in (1, -1, -3, -4, -5, -6, -7):
        return reject('unknown session result or inconsistent prefix counts')
    if stage > 9 or (result == -3) != bool(raw_error):
        return reject('unknown stage or whole callback error/result disagree')
    if failed not in (0, 0x1c0158a8, 0x1c015880, 0x1c015894, 0x1c0158a4):
        return reject('whole failed address outside transaction allowlist')

    body = rows[12:-5]
    groups = []
    for row in body:
        if row[0] == 484:
            groups.append([])
        if not groups:
            return reject('body has records before its first TARGET')
        groups[-1].append(row)
    if len(groups) != attempted:
        return reject('attempted prefix count differs from emitted targets')
    try:
        items = [_pmif_survey_item(i, group) for i, group in enumerate(groups)]
    except (ValueError, IndexError) as error:
        return reject(str(error))
    if any(item['result'] != 1 for item in items[:completed]):
        return reject('completed prefix contains a failed item')
    if any(item['result'] == 1 for item in items[completed:]) or attempted - completed > 1:
        return reject('body must be success prefix then at most one failed item')

    if result == 1:
        if (completed, attempted, failed_index, stage, raw_error, failed) != (6, 6, -1, 9, 0, 0):
            return reject('OBSERVED session needs six complete items and DONE metadata')
    elif stage == 0:
        if (items or completed or attempted or failed_index != -1 or failed or
                result not in (-1, -3, -4)):
            return reject('setup failure contradicts empty session ledger')
    elif stage == 1 and completed == attempted:
        if (attempted >= 6 or failed_index != attempted or failed or
                result not in (-3, -4, -5)):
            return reject('pre-BEGIN failure contradicts observed prefix/next index')
    elif stage == 8:
        if (not items or completed != attempted or failed_index != attempted - 1 or
                failed or result not in (-3, -4, -5)):
            return reject('END failure needs an observed final item and matching index')
    elif 1 <= stage <= 7:
        if (not items or attempted != completed + 1 or failed_index != completed or
                items[-1]['result'] != result or items[-1]['raw_error'] != raw_error or
                items[-1]['failed'] != failed):
            return reject('failed item/whole metadata/result disagree')
        item = items[-1]
        initial, response, final, data, acc, clear = item['slots']
        expected_pa = (0, 0, 0x1c0158a8, 0x1c015880, 0x1c0158a8,
                       0x1c015894, 0x1c0158a4, 0x1c0158a8)[stage]
        if failed != expected_pa:
            return reject('failed stage/address disagree')
        phase_ok = {
            1: not any(item['slots']) and not item['wait'] and not item['final_polls'],
            2: not any(item['slots'][1:]) and not item['wait'] and not item['final_polls'] and
               (initial != 15 or result == -6),
            3: initial == 15 and item['idle'](item['status'][0]) and acc != 15 and not any((response, final, data, clear,
                                                       item['wait'], item['final_polls'])),
            4: acc == 15 and not any((final, data, clear, item['final_polls'])) and
               bool(item['wait']) and not (response == 15 and item['response_state'](item['status'][1])),
            5: response == 15 and item['response_state'](item['status'][1]) and
               data != 15 and not any((final, clear, item['final_polls'])),
            6: data == 15 and clear != 15 and not any((final, item['final_polls'])),
            7: clear == 15 and bool(item['final_polls']) and
               not (final == 15 and item['idle'](item['status'][2])),
        }[stage]
        if not phase_ok or (result == -6 and stage != 2) or (result == -7 and stage not in (4, 7)):
            return reject('failed stage contradicts item progress/status')
    else:
        return reject('negative session has inconsistent terminal stage')

    for item in items:
        index = item['index']
        lines.append(f'PMIF survey item[{index}] SID4:0x{PMIF_SURVEY_TARGETS[index]:04x}: '
                     f'result={item["result"]}, flags=0x{item["flags"]:x}, '
                     f'wait_polls={item["wait"]}, final_polls={item["final_polls"]}; UNVALIDATED')
        for name, word, slot in zip(('initial', 'response', 'final'), item['status'], item['slots']):
            lines.append(f'PMIF survey item[{index}] raw {name} STA=0x{word:08x}, '
                         f'flags=0x{slot:x}; UNVALIDATED')
        if item['word'] is not None:
            lines.append(f'PMIF survey item[{index}] raw RDATA callback word=0x{item["word"]:08x}, '
                         f'low_byte=0x{item["word"] & 255:02x}, '
                         f'timely={int(item["slots"][3] == 15)}; UNVALIDATED')
    lines.append(f'PMIF survey session: result={result}, completed={completed}/6, '
                 f'attempted={attempted}, failed_index={failed_index}, stage={stage}, '
                 f'callback_error={raw_error}, failed_PA=0x{failed:x}; UNVALIDATED')
    lines.append('PMIF survey raw sequence ' + ('OBSERVED' if result == 1 else 'stopped; boot attempt consumed') +
                 '; UNVALIDATED; not valid PMIC data, voltage, frequency or radio readiness')
    return lines


def pull(attempts: int = 45, pause: float = 2.0) -> bytes:
    adb = subprocess.run(['which', 'adb'], capture_output=True, text=True).stdout.strip()
    adb = adb or f'{__import__("os").path.expanduser("~")}/Library/Android/sdk/platform-tools/adb'
    # After a test boot the phone can take a minute to come back, and recovery
    # briefly answers adb before blockdev works. Retry instead of raising on an
    # empty answer: every 0110-0116 run lost its marks that way.
    problem = 'no attempt'
    for _ in range(attempts):
        dev = subprocess.run([adb, 'shell', 'readlink -f /dev/block/by-name/userdata'],
                             capture_output=True, text=True).stdout.strip()
        probe = subprocess.run([adb, 'shell', f'blockdev --getsize64 {dev}'],
                               capture_output=True, text=True)
        size = probe.stdout.strip()
        if dev.startswith('/dev/') and size.isdigit():
            skip = int(size) // 4096 - 1
            out = subprocess.run([adb, 'exec-out',
                                  f'dd if={dev} bs=4096 skip={skip} count=1 2>/dev/null'],
                                 capture_output=True).stdout
            if len(out) == 4096:
                return out
            problem = f'short read: {len(out)} bytes'
        else:
            problem = f'blockdev returned {size!r} for {dev!r}'
        time.sleep(pause)
    raise RuntimeError(f'could not read the mark block: {problem}')


def decode(data: bytes) -> str:
    if len(data) < 4096:
        raise ValueError(f'short read: {len(data)} bytes')
    magic, version, count = struct.unpack_from('<8sII', data, 0)
    if magic != b'SWEETMRK':
        raise ValueError(f'no SWEETMRK record ({magic!r}): no persisted boot marks')
    if version != 1:
        raise ValueError(f'unsupported version {version}')
    if count > (4096 - 16) // 24:
        raise ValueError(f'bad count {count}')
    records = [struct.unpack_from('<IIQQ', data, 16 + i * 24) for i in range(count)]
    build = next((a for code, _pad, a, b in records if code == 99), None)
    lines = [f'# version {version}, {count} marks']
    if build is None:
        lines.append('# No build ID: this may be a stale record from an earlier boot.')
    else:
        lines.append(f'# kernel build ID 0x{build:x}')
    for i, (code, _pad, a, b) in enumerate(records):
        if 70 <= code <= 85:
            field = DISP_FIELDS[code - 70]
            lines.append(f'{i:3d}  {code:3d}  display {field:<28s} = 0x{b:x}')
            continue
        name = NAMES.get(code, f'code {code}')
        if code == 92:
            name = ('display: a=busy skips b=last INTSTA' if build is not None and build >= 0x2302
                    else 'legacy display: a=TE timeouts b=pushes')
        lines.append(f'{i:3d}  {code:3d}  {name:<40s} a=0x{a:x} b=0x{b:x}')
        if code == 201:
            if a == 0xff:
                lines.append('     SPMI initialization failed; no audit reads issued')
            else:
                values = [(b >> (8 * j)) & 0xff for j in range(5)]
                fields = ('ID', 'VRF18_EN', 'VTP_EN', 'VRF18_SEL', 'VTP_SEL')
                lines.append(f'     pass={a >> 32}, errors=0x{a & 0xffffffff:x}, ' +
                             ' '.join(f'{key}=0x{value:02x}'
                                      for key, value in zip(fields, values)))
        if 112 <= code <= 116:
            rx = struct.pack('>II', a, b)
            lines.append('     rx = ' + ' '.join(f'{c:02x}' for c in rx))
        if code in (123, 124):
            idle = (a >> 32) & 0xf
            seen = a & 0xff
            names = ('MI', 'CSB', 'MO', 'CLK')
            parts = []
            for i, label in enumerate(names):
                lo = (seen >> (2 * i)) & 1
                hi = (seen >> (2 * i + 1)) & 1
                parts.append(f'{label}({164 + i})={"toggle" if lo and hi else ("low" if lo else "high")}'
                             if (lo or hi) else f'{label}({164 + i})=?')
            lines.append('     idle(bits MI/CSB/MO/CLK)=%s, %s' %
                         (format(idle, '04b'), ' '.join(parts)))
        if code == 111:
            rx = struct.pack('>II', a >> 32, b >> 32)
            lines.append('     rx = ' + ' '.join(f'{c:02x}' for c in rx) +
                         f', err={a & 0xffffffff}, match={b & 0xffffffff}')
        if code == 91:
            for label, par in (('first', a), ('last', b)):
                if par & 1:
                    lines.append(f'     {label}: translation FAULT (PAR=0x{par:x})')
                else:
                    attr = par >> 56
                    lines.append(f'     {label}: PA page=0x{par & 0x0000fffffffff000:x}, '
                                 f'attributes=0x{attr:02x}' + (' (Normal-NC)' if attr == 0x44 else ''))
    lines.extend(decode_wireless(records))
    lines.extend(decode_wireless_rc(records))
    lines.extend(decode_wireless_pmif(records))
    lines.extend(decode_pmif_probe(records))
    lines.extend(decode_pmif_survey(records))
    return '\n'.join(lines)


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    data = pull() if '--pull' in sys.argv or not args else open(args[0], 'rb').read()
    try:
        print(decode(data))
    except ValueError as e:
        sys.exit(str(e))
    return 0


if __name__ == '__main__':
    sys.exit(main())
