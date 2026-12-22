import { Paper, Table, Text } from "@mantine/core";
import { useElementSize } from "@mantine/hooks";
import { type KeyboardEvent, useState } from "react";
import type { TrendDay } from "../api/client";
import classes from "./PassRateChart.module.css";

const HEIGHT = 220;
const LEFT = 44;
const RIGHT = 48;
const TOP = 16;
const BOTTOM = 26;
const DAY_MS = 24 * 3600 * 1000;

const rate = ({ passed, failed }: TrendDay) => (100 * passed) / (passed + failed);
/** Rounded down, so that 100 % means all of them. */
const percent = (day: TrendDay) => `${Math.floor(rate(day))} %`;
const date = (day: string) =>
  new Date(day).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
const details = (day: TrendDay) =>
  `${day.passed} of ${day.passed + day.failed} passed in ${day.runs} ${day.runs === 1 ? "run" : "runs"}`;

/** `days` are those with runs, the oldest first. `length` is how many days the whole period has. */
export function PassRateChart({ days, length }: { days: TrendDay[]; length: number }) {
  const { ref, width: measured } = useElementSize();
  const [chosen, setChosen] = useState<number | null>(null);
  const width = measured || 640;
  const newest = Date.parse(new Date().toISOString().slice(0, 10));
  const last = Math.max(newest, Date.parse(days.at(-1)!.day));
  const first = Math.min(last - (length - 1) * DAY_MS, Date.parse(days[0]!.day));
  const x = (day: string) =>
    LEFT + ((Date.parse(day) - first) / (last - first || 1)) * (width - LEFT - RIGHT);
  const y = (value: number) => TOP + (1 - value / 100) * (HEIGHT - TOP - BOTTOM);
  const current = chosen === null ? undefined : days[chosen];
  const end = days.at(-1)!;

  const nearest = (position: number) =>
    days.reduce(
      (best, day, i) =>
        Math.abs(x(day.day) - position) < Math.abs(x(days[best]!.day) - position) ? i : best,
      0,
    );
  const onKeyDown = (event: KeyboardEvent) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (event.key === "Escape") setChosen(null);
    if (!step) return;
    event.preventDefault();
    const from = chosen ?? (step < 0 ? days.length : -1);
    setChosen(Math.min(days.length - 1, Math.max(0, from + step)));
  };

  return (
    <div>
      <div ref={ref} style={{ position: "relative" }}>
        <svg
          role="img"
          aria-label="Pass rate per day. Use the arrow keys to read the values."
          className={classes.chart}
          width={width}
          height={HEIGHT}
          tabIndex={0}
          onKeyDown={onKeyDown}
          onBlur={() => setChosen(null)}
          onPointerMove={(event) =>
            setChosen(nearest(event.clientX - event.currentTarget.getBoundingClientRect().left))
          }
          onPointerLeave={() => setChosen(null)}
        >
          {[0, 50, 100].map((value) => (
            <g key={value}>
              <line className={classes.grid} x1={LEFT} x2={width - RIGHT} y1={y(value)} y2={y(value)} />
              <text x={LEFT - 8} y={y(value) + 4} textAnchor="end">
                {value} %
              </text>
            </g>
          ))}
          {[first, last].map((day, i) => (
            <text key={i} x={i ? width - RIGHT : LEFT} y={HEIGHT - 6} textAnchor={i ? "end" : "start"}>
              {date(new Date(day).toISOString())}
            </text>
          ))}
          {current && (
            <line
              className={classes.crosshair}
              x1={x(current.day)}
              x2={x(current.day)}
              y1={TOP}
              y2={HEIGHT - BOTTOM}
            />
          )}
          <polyline
            className={classes.line}
            points={days.map((d) => `${x(d.day)},${y(rate(d))}`).join(" ")}
          />
          {days.map((day) => (
            <circle
              key={day.day}
              className={classes.dot}
              cx={x(day.day)}
              cy={y(rate(day))}
              r={day === current ? 6 : 4}
            />
          ))}
          <text className={classes.value} x={x(end.day) + 10} y={y(rate(end)) + 4}>
            {percent(end)}
          </text>
        </svg>
        {current && (
          <Paper
            role="status"
            withBorder
            shadow="sm"
            px="sm"
            py={6}
            className={classes.tooltip}
            style={
              x(current.day) > width / 2
                ? { right: width - x(current.day) + 12 }
                : { left: x(current.day) + 12 }
            }
          >
            <Text fw={700}>{percent(current)}</Text>
            <Text size="sm" c="dimmed">
              {date(current.day)}: {details(current)}
            </Text>
          </Paper>
        )}
      </div>
      <details>
        <summary>
          <Text span size="sm">
            Show as a table
          </Text>
        </summary>
        <Table aria-label="Pass rate per day">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Day</Table.Th>
              <Table.Th>Pass rate</Table.Th>
              <Table.Th>Scenarios</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {days.toReversed().map((day) => (
              <Table.Tr key={day.day}>
                <Table.Td>{date(day.day)}</Table.Td>
                <Table.Td>{percent(day)}</Table.Td>
                <Table.Td>{details(day)}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </details>
    </div>
  );
}
