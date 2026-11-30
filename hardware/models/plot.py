"""Plot the shared power and generator traces with optional Matplotlib."""

from argparse import ArgumentParser
import csv
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def read_trace(directory, name):
    with (directory / 'traces' / f'{name}.csv').open(newline='') as stream:
        return list(csv.DictReader(stream))


def values(rows, field):
    return [float(row[field]) for row in rows]


def plot(directory):
    fig, (gen_ax, power_ax) = plt.subplots(2, 1, figsize=(10, 7), layout='constrained')
    gen = read_trace(directory, 'pd_gen_loss_and_manual_restart')
    t = values(gen, 'ms')
    gen_ax.plot(t, values(gen, 'sma_v'), label='SMA на нагрузке 50 Ом', color='#166f7a')
    gen_ax.fill_between(t, 0, 1, where=[row['source'] == 'off' for row in gen],
                        transform=gen_ax.get_xaxis_transform(), color='#a74b39', alpha=0.15,
                        label='Питание отсутствует')
    gen_ax.axvline(330, color='#533576', ls='--', alpha=0.8, label='Новый запрос ARM')
    gen_ax.set(title='Генератор после пропадания USB PD', xlabel='Время, мс', ylabel='Напряжение SMA, В')
    gen_ax.legend(loc='center left', bbox_to_anchor=(0.015, 0.67), frameon=False)

    scenarios = (
        ('battery_shared_en', 'Общее разрешение питания', '#a74b39'),
        ('battery_staged_measured_idle_required', 'Раздельный пуск, AUX 55 мА в модели', '#955c1e'),
        ('battery_staged_sensitivity_10ma', 'Раздельный пуск, чувствительность при 10 мА', '#166f7a'),
    )
    for scenario, label, color in scenarios:
        data = read_trace(directory, scenario)
        power_ax.step(values(data, 'ms'), values(data, 'system_w'), where='post', color=color, label=label)
    power_ax.axhline(2.65 * (4.10 - 2.65 * 0.15), color='#533576', ls='--',
                     label='Расчётный предел батареи 9,81 Вт')
    power_ax.set(title='Пуск от батареи 4,10 В', xlabel='Время, мс', ylabel='Запрос на VSYS, Вт')
    power_ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.20), ncols=2, frameon=False)
    for axes in (gen_ax, power_ax):
        axes.grid(alpha=0.18)
        axes.spines[['top', 'right']].set_visible(False)
    fig.savefig(directory / 'joint-traces.png', dpi=170)
    plt.close(fig)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path)
    plot(parser.parse_args().results)
