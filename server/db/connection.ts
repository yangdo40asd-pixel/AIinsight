import mysql from 'mysql2/promise';
import { drizzle, MySql2Database } from 'drizzle-orm/mysql2';
import * as schema from './schema.js';

let pool: mysql.Pool | null = null;
let dbInstance: MySql2Database<typeof schema> | null = null;
let isDbConnected = false;

export function getDbConfig() {
  return {
    host: process.env.DB_HOST || '127.0.0.1',
    port: parseInt(process.env.DB_PORT || '3306', 10),
    user: process.env.DB_USER || 'root',
    password: process.env.DB_PASSWORD || '',
    database: process.env.DB_NAME || 'ai_insight',
    waitForConnections: true,
    connectionLimit: 10,
    queueLimit: 0,
  };
}

export async function initDatabaseConnection(): Promise<boolean> {
  if (!process.env.DB_HOST) {
    isDbConnected = false;
    dbInstance = null;
    console.log('[DB] Running in In-Memory storage mode.');
    return false;
  }

  const config = getDbConfig();
  try {
    pool = mysql.createPool(config);
    // Ping DB to test connection
    const conn = await pool.getConnection();
    await conn.ping();
    conn.release();

    dbInstance = drizzle(pool, { schema, mode: 'default' });
    isDbConnected = true;
    console.log(`[DB] Connected to database at ${config.host}:${config.port}/${config.database}`);
    return true;
  } catch {
    isDbConnected = false;
    dbInstance = null;
    console.log('[DB] External DB unavailable, using In-Memory storage mode.');
    return false;
  }
}

export function getDb(): MySql2Database<typeof schema> | null {
  return dbInstance;
}

export function isDatabaseConnected(): boolean {
  return isDbConnected;
}

export async function closeDatabaseConnection(): Promise<void> {
  if (pool) {
    await pool.end();
    pool = null;
    dbInstance = null;
    isDbConnected = false;
  }
}
